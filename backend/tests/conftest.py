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
