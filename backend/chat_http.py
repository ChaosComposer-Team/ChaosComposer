"""HTTP handler for POST /api/sessions/{session_code}/chat (S1)."""
from __future__ import annotations

import json
import logging
from dataclasses import asdict

import azure.functions as func

from chat_moderation import Moderator, get_moderator
from chat_service import ChatError, RateLimiter, send_chat_message
from pattern_store import CosmosStoreError, json_error
from player_service import RoomRepository
from room_store import ROOM_CODE_PATTERN, normalize_room_code

logger = logging.getLogger(__name__)
_limiter = RateLimiter()


def handle_chat_http(req: func.HttpRequest, repo: RoomRepository, session_code: str, broadcast,
                     moderator: Moderator | None = None, limiter: RateLimiter | None = None) -> func.HttpResponse:
    code = normalize_room_code(session_code or "")
    if not ROOM_CODE_PATTERN.fullmatch(code):
        return json_error("not_found", "Room not found.", 404)
    try:
        body = req.get_json()
    except ValueError:
        return json_error("invalid_request", "Invalid JSON.", 422)
    text = body.get("text") if isinstance(body, dict) else None
    try:
        message = send_chat_message(
            repo, code, req.headers.get("X-Player-Token", ""), text,
            moderator or get_moderator(), limiter or _limiter, broadcast,
        )
    except ChatError as exc:
        return json_error(exc.code, exc.detail, exc.status_code)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Room storage is unavailable.", 503)
    return func.HttpResponse(json.dumps(asdict(message)), status_code=201, mimetype="application/json")