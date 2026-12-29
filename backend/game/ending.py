"""End-game rules inside the existing room lifecycle; no AI dependency."""
from datetime import datetime, timedelta, timezone
from fractions import Fraction

from .pause import resume_game
from .reveal import build_reveal, current_stage, reveal_deadline, skip_stage
from .state import GamePhase, GameState

ENDGAME_PHASES = {
    GamePhase.LISTENING, GamePhase.GUESSING, GamePhase.GUESS_REVEAL,
    GamePhase.PROMPT_REVEAL, GamePhase.VOTING,
}
STAGE_SECONDS = {
    GamePhase.LISTENING: 45, GamePhase.GUESSING: 240,
    GamePhase.GUESS_REVEAL: 8, GamePhase.PROMPT_REVEAL: 20,
    GamePhase.VOTING: 240,
}
PLAYBACK_LEAD_SECONDS = 1
# The awards show before the final results: numbers, Fan Favourite, Master Guesser, Best Track.
# Games with AI prompt matching have one more, before Best Track.
AWARD_SLIDES = 4
MAX_AWARD_SLIDES = 5
AWARD_SLIDE_SECONDS = 6.5


def enter_stage(game: GameState, phase: GamePhase, now: datetime) -> None:
    game.phase = phase
    game.round_started_at = now
    game.round_deadline = now + timedelta(seconds=STAGE_SECONDS[phase])
    if phase == GamePhase.LISTENING:
        # One durable occurrence per chain; the lead stays inside the unchanged
        # listening deadline. Refresh/reconnect reads this same timeline.
        game.endgame["tracks"][active_chain_id(game)].setdefault(
            "playback_started_at", (now + timedelta(seconds=PLAYBACK_LEAD_SECONDS)).isoformat(),
        )
    elif phase == GamePhase.PROMPT_REVEAL:
        track = game.endgame["tracks"][active_chain_id(game)]
        # Rooms that were already in the ending before this feature have no tempos.
        # They keep the fixed duration above.
        if track.get("tempos"):
            track["reveal"] = build_reveal(track["tempos"], now, game.bars)
            game.round_deadline = reveal_deadline(track["reveal"])
    game.state_version += 1


def active_reveal(game: GameState) -> dict | None:
    if game.phase != GamePhase.PROMPT_REVEAL:
        return None
    return game.endgame["tracks"][active_chain_id(game)].get("reveal")


def set_reveal_tempos(game: GameState, tempos: dict[str, list[float]]) -> None:
    """Store the tempo of every version, which sets the length of each reveal stage."""
    for chain_id, values in tempos.items():
        game.endgame["tracks"][chain_id]["tempos"] = values


def advance_reveal(game: GameState, stage_index: int, now: datetime) -> bool:
    """Host "next". A repeated or late command names an old stage and changes nothing."""
    resume_game(game, now)  # "Next" also ends a pause.
    reveal = active_reveal(game)
    if reveal is None or current_stage(reveal, now) != stage_index:
        return False
    updated = skip_stage(reveal, now)
    if updated is None:
        return progress_ending(game, now, host_advance=True)
    game.endgame["tracks"][active_chain_id(game)]["reveal"] = updated
    game.round_deadline = reveal_deadline(updated)
    game.state_version += 1
    return True


def begin_ending(game: GameState) -> None:
    game.endgame = {
        "schema_version": 1, "chain_order": list(game.chain_ids), "chain_index": 0,
        "tracks": {cid: {"guesses": {}, "favourites": {}, "ratings": {}} for cid in game.chain_ids},
        # Future AI owner may populate evaluation separately; human completion never reads it.
        "ai_evaluation": None,
    }
    enter_stage(game, GamePhase.LISTENING, datetime.now(timezone.utc))


def active_chain_id(game: GameState) -> str:
    return game.endgame["chain_order"][game.endgame["chain_index"]]


def active_player_ids(game: GameState) -> list[str]:
    departed = getattr(game, "departed_player_ids", ())
    return [pid for pid in game.player_order if pid not in departed]


def guessers(game: GameState, chain_id: str) -> list[str]:
    # Owners know their prompt; round-one assignees were shown its text.
    known = {pid for pid, cid in game.prompt_chain_ids.items() if cid == chain_id}
    known.update(pid for pid, cid in game.initial_assignments.items() if cid == chain_id)
    return [pid for pid in active_player_ids(game) if pid not in known]


def favourite_targets(game: GameState, chain_id: str, player_id: str) -> list[str]:
    return [pid for pid in game.endgame["tracks"][chain_id]["guesses"] if pid != player_id]


def voting_progress(game: GameState, chain_id: str) -> dict:
    track = game.endgame["tracks"][chain_id]
    active = active_player_ids(game)
    active_set = set(active)
    voters = [pid for pid in active if favourite_targets(game, chain_id, pid)]
    voter_set = set(voters)
    return {
        "favourites": {"submitted": len(set(track["favourites"]) & voter_set), "eligible": len(voters)},
        "ratings": {"submitted": len(set(track["ratings"]) & active_set), "eligible": len(active)},
    }


def guessed_player_ids(game: GameState) -> list[str]:
    if game.phase not in ENDGAME_PHASES or not game.endgame:
        return []
    cid = active_chain_id(game)
    return sorted(game.endgame["tracks"][cid]["guesses"].keys())


def voted_player_ids(game: GameState) -> list[str]:
    if game.phase not in ENDGAME_PHASES or not game.endgame:
        return []
    cid = active_chain_id(game)
    track = game.endgame["tracks"][cid]
    done = []
    for pid in active_player_ids(game):
        if pid not in track["ratings"]:
            continue
        if favourite_targets(game, cid, pid) and pid not in track["favourites"]:
            continue
        done.append(pid)
    return sorted(done)


def calculate_results(game: GameState) -> dict:
    tracks = []
    totals = dict.fromkeys(game.player_order, 0)
    popular = {pid: [] for pid in game.player_order}
    for cid in game.endgame["chain_order"]:
        track = game.endgame["tracks"][cid]
        ratings = list(track["ratings"].values())
        tracks.append({"chain_id": cid, "rating_total": sum(ratings), "rating_count": len(ratings),
                       "average": sum(ratings) / len(ratings) if ratings else None, "rank": None})
        counts = dict.fromkeys(track["guesses"], 0)
        for target in track["favourites"].values():
            totals.setdefault(target, 0)
            totals[target] += 1
            counts.setdefault(target, 0)
            counts[target] += 1
        for pid, count in counts.items():
            popular.setdefault(pid, []).append({"chain_id": cid, "text": track["guesses"].get(pid, ""), "votes": count})
    # Exact rational comparisons give joint competition ranks without rounded ties.
    def score(row):
        return Fraction(row["rating_total"], row["rating_count"]) if row["rating_count"] else Fraction(-1)
    tracks.sort(key=score, reverse=True)
    previous = None
    rank = None
    for index, row in enumerate(tracks):
        if row["rating_count"]:
            if score(row) != previous:
                rank = index + 1
            row["rank"] = rank
            previous = score(row)
    fans = []
    previous = None
    rank = 0
    for index, pid in enumerate(sorted(game.player_order, key=lambda pid: totals[pid], reverse=True)):
        if totals[pid] != previous:
            rank = index + 1
        previous = totals[pid]
        best = max(popular[pid], key=lambda item: item["votes"], default=None)
        fans.append({"player_id": pid, "votes": totals[pid], "rank": rank, "most_popular_guess": best})
    return {"best_tracks": tracks, "fan_favourites": fans, "ai_evaluation": None}


def award_slides(game: GameState) -> int:
    return MAX_AWARD_SLIDES if game.endgame.get("prompt_matching") else AWARD_SLIDES


def set_awards_show(game: GameState, slide: int, auto: bool, now: datetime) -> None:
    """Shared position in the awards show. The number of slides itself means the final results.

    With `auto`, every browser derives the current slide from `started_at` and the server clock.
    """
    game.endgame["show"] = {"slide": slide, "auto": auto, "started_at": now.isoformat()}
    game.state_version += 1


def progress_ending(game: GameState, now: datetime, *, host_advance: bool = False) -> bool:
    """One effective transition per saved revision; deadlines are server timestamps."""
    if game.phase not in ENDGAME_PHASES:
        return False
    if game.paused_at:
        if not host_advance:
            return False
        resume_game(game, now)
    expired = game.round_deadline is not None and now >= game.round_deadline
    cid = active_chain_id(game)
    track = game.endgame["tracks"][cid]
    next_phase = None
    if game.phase == GamePhase.LISTENING and (expired or host_advance):
        next_phase = GamePhase.GUESSING
    elif game.phase == GamePhase.GUESSING and (expired or host_advance or set(guessers(game, cid)) <= set(track["guesses"])):
        next_phase = GamePhase.GUESS_REVEAL
    elif game.phase == GamePhase.GUESS_REVEAL and (expired or host_advance):
        next_phase = GamePhase.PROMPT_REVEAL
    elif game.phase == GamePhase.PROMPT_REVEAL and (expired or host_advance):
        next_phase = GamePhase.VOTING
    elif game.phase == GamePhase.VOTING:
        progress = voting_progress(game, cid)
        if expired or host_advance or all(p["submitted"] == p["eligible"] for p in progress.values()):
            track["completed_at"] = now.isoformat()
            track["expired"] = expired
            if game.endgame["chain_index"] + 1 < len(game.endgame["chain_order"]):
                game.endgame["chain_index"] += 1
                next_phase = GamePhase.LISTENING
            else:
                game.phase = GamePhase.FINISHED
                game.round_deadline = None
                game.round_started_at = None
                game.endgame["completed_at"] = now.isoformat()
                game.endgame["results"] = calculate_results(game)
                set_awards_show(game, 0, True, now)
                return True
    if next_phase:
        enter_stage(game, next_phase, now)
        return True
    return False
