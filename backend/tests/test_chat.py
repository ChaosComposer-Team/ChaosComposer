import hashlib
import json

import azure.functions as func
import pytest

from chat_http import handle_chat_http
import prompt_moderation
from ai_service import AIFilteredError, AIRateLimitError, AIUnavailableError
from chat_moderation import (
    DevModerator, ModerationResult, ModerationUnavailableError, PromptPolicyModerator,
    get_moderator, set_moderator,
)
from chat_service import ChatError, RateLimiter, clean_text, send_chat_message
from models import GameStatus, PlayerInfo, SessionState
from player_service import StoredRoom

TOKEN = "sam-secret"


def stored_room(code="K7QX"):
    state = SessionState(
        session_code=code, status=GameStatus.lobby, state_version=0, current_round=0, total_rounds=0,
        players=[PlayerInfo(player_id="p1", name="Sam", is_host=True, is_ready=False)],
        prompted_player_ids=[], submitted_player_ids=[],
    )
    return StoredRoom(state=state, token_hashes={"p1": hashlib.sha256(TOKEN.encode()).hexdigest()}, etag="e1")


class Repo:
    def __init__(self, room=None):
        self.room = room

    def get_room(self, code):
        return self.room if self.room and self.room.state.session_code == code else None


class Allow:
    def check(self, text):
        return ModerationResult(True)


class Block:
    def check(self, text):
        return ModerationResult(False, "test")


class Down:
    def check(self, text):
        raise ModerationUnavailableError("down")


def send(text="hello", token=TOKEN, moderator=None, limiter=None, repo=None, sent=None, code="K7QX"):
    sent = sent if sent is not None else []
    return send_chat_message(repo or Repo(stored_room()), code, token, text, moderator or Allow(),
                             limiter or RateLimiter(), sent.append), sent


def test_member_message_is_broadcast_to_that_room_only():
    message, sent = send("  hi team  ")
    assert message.text == "hi team" and message.player_name == "Sam" and message.player_id == "p1"
    [event] = json.loads(sent[0])
    assert event["groupName"] == "K7QX" and event["target"] == "chatMessage"
    assert event["arguments"][0]["text"] == "hi team"
    assert "token" not in sent[0].lower()


@pytest.mark.parametrize("bad", ["", "   ", None, 5, "x" * 201])
def test_invalid_text_is_rejected_before_moderation(bad):
    class Boom:
        def check(self, text):
            raise AssertionError("must not be called")
    with pytest.raises(ChatError) as exc:
        send(bad, moderator=Boom())
    assert exc.value.status_code == 422


def test_control_characters_are_removed():
    assert clean_text("he\x00l\x07lo\n") == "hello"


def test_unknown_room_and_bad_token():
    with pytest.raises(ChatError) as exc:
        send(repo=Repo(None))
    assert exc.value.status_code == 404
    with pytest.raises(ChatError) as exc:
        send(token="wrong")
    assert exc.value.status_code == 401
    with pytest.raises(ChatError) as exc:
        send(token="")
    assert exc.value.status_code == 401


def test_blocked_message_is_rejected_and_never_broadcast():
    sent = []
    with pytest.raises(ChatError) as exc:
        send(moderator=Block(), sent=sent)
    assert (exc.value.status_code, exc.value.code) == (422, "message_rejected")
    assert sent == []


def test_moderation_failure_fails_closed():
    sent = []
    with pytest.raises(ChatError) as exc:
        send(moderator=Down(), sent=sent)
    assert (exc.value.status_code, exc.value.code) == (503, "moderation_unavailable")
    assert sent == []


def test_rate_limit_applies_per_player_and_recovers():
    now = [0.0]
    limiter = RateLimiter(max_events=2, window=10, clock=lambda: now[0])
    send(limiter=limiter)
    send(limiter=limiter)
    with pytest.raises(ChatError) as exc:
        send(limiter=limiter)
    assert exc.value.status_code == 429
    now[0] = 11.0
    send(limiter=limiter)


def test_default_moderator_is_the_shared_prompt_moderation():
    set_moderator(None)
    assert isinstance(get_moderator({}), PromptPolicyModerator)


def test_dev_moderator_is_enabled_locally_without_website_site_name():
    set_moderator(None)
    assert isinstance(get_moderator({"CHAT_MODERATION_MODE": "dev"}), DevModerator)


def test_dev_moderator_is_ignored_in_azure_deployment():
    set_moderator(None)
    moderator = get_moderator({"CHAT_MODERATION_MODE": "dev", "WEBSITE_SITE_NAME": "func-prod"})
    assert isinstance(moderator, PromptPolicyModerator)


def decision(allowed, category):
    return prompt_moderation.ModerationDecision(allowed=allowed, category=category,
                                                explanation="" if allowed else "nope")


def test_prompt_moderation_allowed_message_passes(monkeypatch):
    seen = []
    monkeypatch.setattr(prompt_moderation, "moderate_prompt", lambda text: seen.append(text) or decision(True, "allowed"))
    assert PromptPolicyModerator().check("great beat!").allowed is True
    assert seen == ["great beat!"]


def test_prompt_moderation_rejection_blocks_with_its_category(monkeypatch):
    monkeypatch.setattr(prompt_moderation, "moderate_prompt", lambda text: decision(False, "harassment"))
    result = PromptPolicyModerator().check("you are awful")
    assert (result.allowed, result.reason) == (False, "harassment")


def test_provider_content_filter_counts_as_blocked(monkeypatch):
    def filtered(text):
        raise AIFilteredError("filtered")
    monkeypatch.setattr(prompt_moderation, "moderate_prompt", filtered)
    assert PromptPolicyModerator().check("x").allowed is False


def test_invalid_text_is_blocked_not_approved(monkeypatch):
    def invalid(text):
        raise ValueError("bad")
    monkeypatch.setattr(prompt_moderation, "moderate_prompt", invalid)
    assert PromptPolicyModerator().check("x").allowed is False


@pytest.mark.parametrize("error", [AIUnavailableError("down"), AIRateLimitError("slow down")])
def test_ai_outage_or_quota_fails_closed(monkeypatch, error):
    def fail(text):
        raise error
    monkeypatch.setattr(prompt_moderation, "moderate_prompt", fail)
    with pytest.raises(ModerationUnavailableError):
        PromptPolicyModerator().check("hello")


def test_ai_outage_surfaces_as_503_and_nothing_is_sent(monkeypatch):
    def fail(text):
        raise AIUnavailableError("down")
    monkeypatch.setattr(prompt_moderation, "moderate_prompt", fail)
    sent = []
    with pytest.raises(ChatError) as exc:
        send(moderator=PromptPolicyModerator(), sent=sent)
    assert (exc.value.status_code, exc.value.code) == (503, "moderation_unavailable")
    assert sent == []


def test_dev_mode_is_opt_in_and_uses_blocklist():
    moderator = get_moderator({"CHAT_MODERATION_MODE": "dev", "CHAT_DEV_BLOCKLIST": "badword, other"})
    assert isinstance(moderator, DevModerator)
    assert moderator.check("a BADWORD here").allowed is False
    assert moderator.check("fine").allowed is True


def test_registered_moderator_wins_over_dev_mode():
    try:
        set_moderator(Block())
        assert isinstance(get_moderator({"CHAT_MODERATION_MODE": "dev"}), Block)
    finally:
        set_moderator(None)


def http(body, token=TOKEN, code="K7QX", moderator=None, repo=None, raw=None):
    req = func.HttpRequest(method="POST", url=f"/api/sessions/{code}/chat",
                           body=raw if raw is not None else json.dumps(body).encode(),
                           headers={"X-Player-Token": token})
    sent = []
    return handle_chat_http(req, repo or Repo(stored_room()), code, sent.append,
                            moderator or Allow(), RateLimiter()), sent


def test_http_success_returns_201_and_broadcasts():
    response, sent = http({"text": "hello"})
    assert response.status_code == 201 and json.loads(response.get_body())["text"] == "hello"
    assert len(sent) == 1


@pytest.mark.parametrize("kwargs,status", [
    ({"body": {"text": "hi"}, "token": "nope"}, 401),
    ({"body": {"text": "hi"}, "code": "ZZZZ"}, 404),
    ({"body": {"text": "hi"}, "code": "BAD"}, 404),
    ({"body": {"nope": 1}}, 422),
    ({"body": None, "raw": b"not json"}, 422),
    ({"body": {"text": "hi"}, "moderator": Block()}, 422),
    ({"body": {"text": "hi"}, "moderator": Down()}, 503),
])
def test_http_error_statuses(kwargs, status):
    response, sent = http(**kwargs)
    assert response.status_code == status
    assert sent == []
    assert "detail" in json.loads(response.get_body())