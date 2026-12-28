"""Room chat logic (S1): validate, rate-limit, moderate, then deliver to one room.

Messages are temporary: they are only broadcast, never stored, so there is no chat
history and nothing to clean up. Delivery uses the existing SignalR room group.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
import uuid
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Callable

from chat_moderation import ModerationUnavailableError, Moderator
from player_service import LobbyError, RoomRepository, authenticate_player

logger = logging.getLogger(__name__)

MAX_MESSAGE_LENGTH = 200
RATE_LIMIT_MESSAGES = 3
RATE_LIMIT_WINDOW_SECONDS = 10.0
CHAT_EVENT = "chatMessage"

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class ChatError(Exception):
    def __init__(self, status_code: int, code: str, detail: str):
        super().__init__(detail)
        self.status_code, self.code, self.detail = status_code, code, detail


@dataclass(frozen=True)
class ChatMessage:
    id: str
    session_code: str
    player_id: str
    player_name: str
    text: str
    sent_at: str


MAX_TRACKED_KEYS = 5000


class RateLimiter:
    """Sliding window per key. In memory, so it is per Function instance (a basic guard, not a global quota)."""

    def __init__(self, max_events: int = RATE_LIMIT_MESSAGES, window: float = RATE_LIMIT_WINDOW_SECONDS,
                 clock: Callable[[], float] = time.monotonic, max_keys: int = MAX_TRACKED_KEYS):
        self._max, self._window, self._clock, self._max_keys = max_events, window, clock, max_keys
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            events = self._events.get(key)
            if events is None:
                if len(self._events) >= self._max_keys:
                    for stale in [k for k, v in self._events.items() if not v or now - v[-1] >= self._window]:
                        del self._events[stale]
                while len(self._events) >= self._max_keys:
                    oldest_key = min(self._events, key=lambda k: self._events[k][-1] if self._events[k] else float("-inf"))
                    del self._events[oldest_key]
                events = deque()
                self._events[key] = events
            while events and now - events[0] >= self._window:
                events.popleft()
            if len(events) >= self._max:
                return False
            events.append(now)
            return True


def clean_text(raw: object) -> str:
    if not isinstance(raw, str):
        raise ChatError(422, "invalid_request", "Message text is required.")
    text = unicodedata.normalize("NFC", _CONTROL_CHARS.sub("", raw)).strip()
    if not text:
        raise ChatError(422, "invalid_request", "Message cannot be empty.")
    if len(text) > MAX_MESSAGE_LENGTH:
        raise ChatError(422, "invalid_request", f"Message must be {MAX_MESSAGE_LENGTH} characters or fewer.")
    return text


def send_chat_message(
    repo: RoomRepository,
    session_code: str,
    player_token: str,
    raw_text: object,
    moderator: Moderator,
    limiter: RateLimiter,
    broadcast: Callable[[str], None],
    now: datetime | None = None,
) -> ChatMessage:
    """Validate and moderate a message, then deliver it to this room only."""
    stored = repo.get_room(session_code)
    if stored is None:
        raise ChatError(404, "not_found", "Room not found.")
    try:
        sender = authenticate_player(stored, player_token)  # also proves they are in THIS room
    except LobbyError as exc:
        raise ChatError(exc.status_code, "unauthorized", str(exc)) from None

    text = clean_text(raw_text)

    if not limiter.allow(f"{session_code}:{sender.player_id}"):
        raise ChatError(429, "rate_limited", "You are sending messages too quickly. Wait a moment.")

    try:
        verdict = moderator.check(text)
    except ModerationUnavailableError:
        # Never approve unchecked content.
        logger.warning("Chat moderation unavailable; message rejected.")
        raise ChatError(503, "moderation_unavailable", "Chat is temporarily unavailable.") from None
    if not verdict.allowed:
        logger.info("Chat message blocked by moderation.")  # never log message text
        raise ChatError(422, "message_rejected", "That message was blocked. Please rephrase it.")

    message = ChatMessage(
        id=uuid.uuid4().hex,
        session_code=session_code,
        player_id=sender.player_id,
        player_name=sender.name,
        text=text,
        sent_at=(now or datetime.now(timezone.utc)).isoformat(),
    )
    # Same envelope as the gameplay events: GameNotifications posts it to the room's SignalR group.
    broadcast(json.dumps([{"groupName": session_code, "target": CHAT_EVENT, "arguments": [asdict(message)]}]))
    return message