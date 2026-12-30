from unittest.mock import Mock
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prompt_moderation


@pytest.fixture(autouse=True)
def moderation_ai(monkeypatch):
    """New external dependency: deterministic allow response for existing game tests.

    Moderation tests override this response or inject an explicit service. The
    real moderator, schema validation and HTTP admission logic still execute.
    Other shared AI consumers and the existing opt-in live tests are unaffected.
    """
    service = Mock()
    service.generate_structured.return_value = prompt_moderation.ModerationClassification(allowed=True, category="allowed")
    monkeypatch.setattr(prompt_moderation, "get_ai_service", lambda: service)
    return service


@pytest.fixture(autouse=True)
def reset_process_state(monkeypatch):
    """Isolate process-wide rate limiters, caches, moderator overrides, and usage context."""
    from chat_service import RateLimiter

    function_app = sys.modules.get("function_app")
    if function_app is not None:
        monkeypatch.setattr(function_app, "_prompt_limiter", RateLimiter(max_events=5, window=30.0))
        monkeypatch.setattr(function_app, "_suggestion_limiter", RateLimiter(max_events=5, window=30.0))
        monkeypatch.setattr(function_app, "_starter_limiter", RateLimiter(max_events=10, window=30.0))

    chat_http = sys.modules.get("chat_http")
    if chat_http is not None:
        monkeypatch.setattr(chat_http, "_limiter", RateLimiter())

    yield

    chat_moderation = sys.modules.get("chat_moderation")
    if chat_moderation is not None:
        chat_moderation.set_moderator(None)

    game_usage = sys.modules.get("game_usage")
    if game_usage is not None:
        game_usage.reset_current_game()
