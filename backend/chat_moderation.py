"""Moderation for room chat.

Chat has no moderation of its own. By default every message goes through the shared
prompt moderation service (prompt_moderation.moderate_prompt, the same check that
guards game prompts). If that check cannot give a verdict, chat FAILS CLOSED: the
message is rejected, never let through.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Mapping, Protocol

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModerationResult:
    allowed: bool
    reason: str | None = None  # for logs only; never shown to other players


class ModerationUnavailableError(Exception):
    """The moderation service could not give a verdict (timeout, quota, not configured)."""


class Moderator(Protocol):
    def check(self, text: str) -> ModerationResult:
        """Return a verdict, or raise ModerationUnavailableError if none can be given."""
        ...


class PromptPolicyModerator:
    """The default: reuse the shared AI prompt moderation (policy prompt-policy-v1)."""

    def check(self, text: str) -> ModerationResult:
        # Imported here so this module loads without the AI service, and so tests can swap the call.
        import prompt_moderation
        from ai_service import AIError, AIFilteredError

        try:
            decision = prompt_moderation.moderate_prompt(text)
        except ValueError:
            return ModerationResult(False, "invalid text")
        except AIFilteredError:
            return ModerationResult(False, "blocked by the AI provider's content filter")
        except AIError as error:
            raise ModerationUnavailableError(f"AI moderation unavailable ({error.code}).") from None
        if decision.allowed:
            return ModerationResult(True)
        return ModerationResult(False, decision.category)


class DevModerator:
    """LOCAL DEVELOPMENT ONLY (CHAT_MODERATION_MODE=dev). Blocks terms from CHAT_DEV_BLOCKLIST.

    This is a stand-in so chat can be tried before the shared AI moderation exists.
    It is not a real moderation system and must not be used in the deployed app.
    """

    def __init__(self, blocked_terms: list[str]):
        self._terms = [term.lower() for term in blocked_terms if term]

    def check(self, text: str) -> ModerationResult:
        lowered = text.lower()
        if any(term in lowered for term in self._terms):
            return ModerationResult(False, "dev blocklist match")
        return ModerationResult(True)


_registered: Moderator | None = None


def set_moderator(moderator: Moderator | None) -> None:
    """Replace the default moderator (for example to use a different service). None restores it."""
    global _registered
    _registered = moderator


def get_moderator(env: Mapping[str, str] | None = None) -> Moderator:
    env = os.environ if env is None else env
    if _registered is not None:
        return _registered
    if env.get("CHAT_MODERATION_MODE", "").strip().lower() == "dev":
        if env.get("WEBSITE_SITE_NAME"):
            logger.warning("Ignoring CHAT_MODERATION_MODE=dev in Azure deployment; using fail-closed PromptPolicyModerator.")
            return PromptPolicyModerator()
        terms = [t.strip() for t in env.get("CHAT_DEV_BLOCKLIST", "").split(",")]
        return DevModerator(terms)
    return PromptPolicyModerator()