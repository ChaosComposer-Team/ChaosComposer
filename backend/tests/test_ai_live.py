import os
from uuid import uuid4

import pytest

from ai_service import get_ai_service
from ai_smoke import check_chat_structure, check_chat_text, check_embedding_deployment


pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_AZURE_OPENAI_LIVE_TESTS") != "1",
    reason="Live Azure OpenAI calls require RUN_AZURE_OPENAI_LIVE_TESTS=1.",
)


def test_azure_openai_chat_text():
    check_chat_text(get_ai_service(), uuid4())


def test_azure_openai_chat_structure():
    check_chat_structure(get_ai_service(), uuid4())


def test_azure_openai_embedding_deployment():
    dimensions = check_embedding_deployment(get_ai_service(), uuid4())
    print(f"Embedding dimensions: {dimensions}")
    assert dimensions > 0
