"""Host pause for every timed stage.

While `paused_at` is set, the game clock stands still at that moment, so no deadline can
pass and the musical reveal stays on its stage. Contributions are still saved. Resuming
moves the remaining timeline forward by the length of the pause.
"""
from datetime import datetime, timedelta

from .reveal import shift_reveal
from .state import GamePhase, GameState


def game_clock(game: GameState, now: datetime) -> datetime:
    return min(now, game.paused_at) if game.paused_at else now


def pause_game(game: GameState, now: datetime) -> bool:
    if game.paused_at:
        return False
    if game.round_deadline is None or now >= game.round_deadline:
        raise ValueError("There is no running timer to pause.")
    game.paused_at = now
    game.state_version += 1
    return True


def resume_game(game: GameState, now: datetime) -> bool:
    if not game.paused_at:
        return False
    paused_at, game.paused_at = game.paused_at, None
    length = max(now - paused_at, timedelta(0))
    if game.round_started_at:
        game.round_started_at += length
    if game.round_deadline:
        game.round_deadline += length
    if game.phase in (GamePhase.LISTENING, GamePhase.PROMPT_REVEAL):
        track = game.endgame["tracks"][game.endgame["chain_order"][game.endgame["chain_index"]]]
        if game.phase == GamePhase.LISTENING and track.get("playback_started_at"):
            track["playback_started_at"] = (datetime.fromisoformat(track["playback_started_at"]) + length).isoformat()
        elif game.phase == GamePhase.PROMPT_REVEAL and track.get("reveal"):
            track["reveal"] = shift_reveal(track["reveal"], paused_at, length)
    game.state_version += 1
    return True
