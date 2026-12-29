"""Two log lines for each game, so that the monitoring workbook can show what a game used.

A game gets a random ID when it starts. The room code, players and prompts are never logged.
Cost queries: infra/monitoring/queries/cost_*.kql. Log format: docs/monitoring.md.
"""

from contextvars import ContextVar
from datetime import datetime, timezone
import logging
from typing import Any
from uuid import uuid4

logger = logging.getLogger(__name__)

# The game whose room this invocation read last. Queue jobs use it, because their URL has no room code.
_current: ContextVar[str | None] = ContextVar("game_usage_current", default=None)


def reset_current_game() -> None:
    _current.set(None)


def current_game() -> str:
    return _current.get() or "none"


def note_room(room_doc: dict[str, Any]) -> None:
    _current.set((room_doc.get("usage") or {}).get("game"))


def game_started(room_doc: dict[str, Any], now: datetime | None = None) -> str:
    """Give the game its ID. Log the returned line once the room is saved."""
    state = room_doc["state"]
    usage = {"game": uuid4().hex[:12], "started_at": (now or datetime.now(timezone.utc)).isoformat()}
    room_doc["usage"] = usage
    return (f"game_event event=started game={usage['game']} players={len(room_doc['player_order'])} "
            f"mode={state['game_mode']} bars={state['bars']} rounds={state['total_rounds']}")


def game_ended(room_doc: dict[str, Any], now: datetime | None = None) -> str | None:
    """Return a line for the first save after a game ended. Call it before every save of a room."""
    state, usage = room_doc.get("state") or {}, room_doc.get("usage")
    if state.get("status") == "lobby":  # Play again: the next start gets a new ID.
        room_doc.pop("usage", None)
        return None
    if state.get("status") != "finished" or not usage or usage.get("outcome"):
        return None
    outcome = "completed" if not state.get("ended_early") else "abandoned" if state.get("abandon_reason") else "cancelled"
    seconds = ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(usage["started_at"])).total_seconds()
    room_doc["usage"] = {**usage, "outcome": outcome}
    return f"game_event event=ended game={usage['game']} outcome={outcome} duration_s={max(0, seconds):.0f}"
