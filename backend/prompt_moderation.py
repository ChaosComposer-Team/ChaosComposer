"""Integration point for prompt moderation (owner: Ayushi).

No moderation is implemented yet: every text is currently allowed. Existing length
validation and Azure OpenAI's own content filter still apply.
"""


def is_prompt_allowed(text: str) -> bool:
    """Return whether a prompt, guidance or theme may be used in a game.

    Callers already run this on submitted prompts, AI guidance, challenge themes and
    every generated or ready-made idea. Implement the check here and handle
    dependency failures inside it, so that callers only ever receive a bool.
    """
    return True
