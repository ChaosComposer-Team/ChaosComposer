"""Schedule, store and publish the AI prompt matching of every finished chain.

final composition + original prompt -> existing AI queue -> chain document -> awards and results
See docs/prompt-matching.md.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from ai_job_service import AIJobContext, AIJobService, register_ai_job_handler
from ai_jobs import AIJobRetryableError
from endgame_ai import match_id as build_match_id
from game.ending import ENDGAME_PHASES
from game.state import GamePhase
from gameplay_service import StaleRoomError, apply_game_state_to_room_doc, room_doc_to_game_state
from musical_evolution import chain_revision, read_snapshot
from pattern_store import StaleChainError
from prompt_matching import (
    FEATURE, MATCH_VERSION, MIN_AWARD_ASPECTS, MIN_AWARD_SCORE, MIN_EVENTS, CompositionTooLargeError, evaluate_match, limitations,
    match_score, measured_verdict, musical,
)

JOB_TYPE_PROMPT_MATCHING = "prompt_matching"
MAX_JOB_ATTEMPTS = 3
# After this, the screen stops waiting and shows that there is no result.
PENDING_LIMIT = timedelta(minutes=5)


# --- Scheduling ----------------------------------------------------------------

def schedule_prompt_matching(
    service: AIJobService, session_code: str, room_repo, chain_repo, *, now: datetime | None = None, room_doc=None,
) -> int:
    """Queue one evaluation for each chain. Safe to call on every request.

    It starts after the first listening stage. The results are only needed after the last vote, and
    the commentary for the first reveal, which players see much earlier, gets the AI capacity first.
    """
    now = now or datetime.now(timezone.utc)
    room_doc = room_doc or room_repo.get_room(session_code)
    if room_doc is None:
        return 0
    game = room_doc_to_game_state(room_doc)
    if not game.prompt_matching:
        return 0  # The host turned it off. Without a request, the results and the awards leave it out too.
    if game.phase not in ENDGAME_PHASES or not game.endgame.get("chain_order") or game.endgame.get("prompt_matching"):
        return 0
    if game.phase == GamePhase.LISTENING and not game.endgame.get("chain_index"):
        return 0
    # Private bookkeeping only: the public state version does not change.
    game.endgame["prompt_matching"] = {"requested_at": now.isoformat()}
    try:
        room_repo.save_room(apply_game_state_to_room_doc(room_doc, game))
    except StaleRoomError:
        return 0  # Another request changed the room. The next one tries again if needed.
    queued = 0
    for chain_id in game.endgame["chain_order"]:
        chain = chain_repo.get_chain(game.id, chain_id)
        if chain is None or not chain.get("versions"):
            continue
        revision = chain_revision(chain)
        service.enqueue_job(
            game.id, JOB_TYPE_PROMPT_MATCHING, build_match_id(game), chain_id,
            {"revision": revision}, now=now, revision=f"{MATCH_VERSION}-{revision}",
        )
        queued += 1
    return queued


# --- Worker --------------------------------------------------------------------

def _current(chain: dict, revision: str | None = None) -> dict | None:
    record = chain.get("prompt_matching")
    if not record or record.get("match_version") != MATCH_VERSION or (revision and record.get("revision") != revision):
        return None
    return record


def _store(chain_repo, room_id: str, chain_id: str, revision: str, record: dict) -> str:
    """Save one result for each chain revision. The first result wins."""
    for _ in range(5):
        chain = chain_repo.get_chain(room_id, chain_id)
        if chain is None or chain_revision(chain) != revision:
            return "stale"
        existing = _current(chain, revision)
        if existing:
            return existing["status"]
        chain["prompt_matching"] = {
            "schema_version": 1, "match_version": MATCH_VERSION, "revision": revision,
            "completed_at": datetime.now(timezone.utc).isoformat(), **record,
        }
        try:
            chain_repo.save_chain(chain)
            return record["status"]
        except StaleChainError:
            continue
    raise AIJobRetryableError("The chain document is busy.")


def _unavailable(reason: str, correlation_id: str | None) -> dict:
    from ai_service import record_ai_fallback

    record_ai_fallback(FEATURE, reason, correlation_id)
    return {"status": "unavailable"}


def _final_snapshot(chain: dict):
    return read_snapshot(max(chain["versions"], key=lambda version: version["round"])["pattern"])


def handle_prompt_matching(ctx: AIJobContext) -> dict[str, Any]:
    """Queue handler. Returns a summary without any musical or player content."""
    from ai_service import AIError, AIUnavailableError, get_ai_service

    room_doc = ctx.room_repo.get_room(ctx.room_id)
    chain = ctx.chain_repo.get_chain(ctx.room_id, ctx.chain_id)
    revision = ctx.payload.get("revision")
    if (
        room_doc is None or chain is None or chain_revision(chain) != revision
        or build_match_id(room_doc_to_game_state(room_doc)) != ctx.match_id
    ):
        return {"status": "stale", "calls": 0}
    existing = _current(chain, revision)
    if existing:
        return {"status": existing["status"], "calls": 0}

    snapshot, calls = _final_snapshot(chain), 0
    if snapshot is None:
        record = _unavailable("invalid_pattern", ctx.correlation_id)
    elif len(snapshot.events) < MIN_EVENTS:
        # Almost nothing to judge. That is a result, not a failure, and it needs no AI.
        record = {"status": "unscored", "limitations": limitations(snapshot)}
    else:
        try:
            result = evaluate_match(snapshot, chain["original_prompt"], ctx.ai_service or get_ai_service(), correlation_id=ctx.correlation_id)
        except CompositionTooLargeError:
            record = _unavailable("score_too_large", ctx.correlation_id)
        except AIUnavailableError as exc:
            if ctx.attempt < MAX_JOB_ATTEMPTS:
                raise  # The existing queue retries it.
            record = _unavailable(exc.code, ctx.correlation_id)
        except AIError as exc:
            record = _unavailable(exc.code, ctx.correlation_id)
        else:
            calls, score = result.calls, match_score(result.aspects, snapshot)
            if score is None and result.problems:
                record = _unavailable("invalid_output", ctx.correlation_id)
            else:
                record = {
                    "status": "unscored" if score is None else "ready", "score": score, "category": result.wishes.category,
                    "verdict": None if score is None else result.verdict or measured_verdict(result.aspects),
                    "aspects": result.aspects, "limitations": limitations(snapshot, result),
                }
    return {"status": _store(ctx.chain_repo, ctx.room_id, ctx.chain_id, revision, record), "calls": calls}


def handle_matching_failure(ctx: AIJobContext) -> None:
    """Runs when the queue gives up, so that the state never stays pending."""
    revision = ctx.payload.get("revision")
    if revision:
        _store(ctx.chain_repo, ctx.room_id, ctx.chain_id, revision, _unavailable("job_failed", ctx.correlation_id))


register_ai_job_handler(JOB_TYPE_PROMPT_MATCHING, handle_prompt_matching, on_failure=handle_matching_failure)


# --- Projection ------------------------------------------------------------------

def _project(chain: dict | None, chain_id: str, waiting: bool) -> dict:
    record = _current(chain) if chain else None
    if record is None:
        return {"chain_id": chain_id, "status": "pending" if waiting else "unavailable"}
    result = {"chain_id": chain_id, "status": record["status"], "limitations": record.get("limitations", [])}
    if record["status"] == "ready":
        result |= {
            "score": record["score"], "category": record["category"], "verdict": record["verdict"],
            "aspects": [{key: item[key] for key in ("aspect", "fit", "wants", "music_shows")} for item in record["aspects"]],
        }
    return result


def _supported(row: dict) -> bool:
    """A clear enough match, based on enough music, to win the award."""
    return row["status"] == "ready" and row["score"] >= MIN_AWARD_SCORE and len(musical(row["aspects"])) >= MIN_AWARD_ASPECTS


def project_prompt_matching(game, chain_repo, now: datetime) -> dict | None:
    """All evaluations for the awards. None if this game never asked for them.

    Call it only for a finished game: ratings must not depend on what the AI thinks.
    """
    requested = (game.endgame.get("prompt_matching") or {}).get("requested_at")
    if game.phase != GamePhase.FINISHED or not requested or game.endgame.get("ended_early"):
        return None
    waiting = now - datetime.fromisoformat(requested) < PENDING_LIMIT
    rows = [_project(chain_repo.get_chain(game.id, chain_id), chain_id, waiting) for chain_id in game.endgame["chain_order"]]
    pending = any(row["status"] == "pending" for row in rows)
    supported = [row for row in rows if _supported(row)]
    best = max((row["score"] for row in supported), default=None)
    return {
        "status": "pending" if pending else "completed" if any(row["status"] != "unavailable" for row in rows) else "unavailable",
        # No early winner: a late result could still beat it.
        "winner_ids": [] if pending else [row["chain_id"] for row in supported if row["score"] == best],
        "chains": rows,
    }
