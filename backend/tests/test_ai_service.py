import json
import logging
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from uuid import UUID

import httpx
import pytest
from azure.core.exceptions import ClientAuthenticationError
from pydantic import BaseModel, ConfigDict

import ai_service
from ai_service import (
    AIAuthenticationError,
    AIConfigurationError,
    AIFilteredError,
    AIRateLimitError,
    AIRequestError,
    AIResponseError,
    AITimeoutError,
    get_ai_service,
)

INVOCATION_ID = UUID("9cef687e-09dc-471e-bfd8-cf70e5dfcf23")
PRIVATE_TEXT = "private player text"
PRIVATE_TOKEN = "test-entra-token"


class Challenge(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    instruction: str
    beats: int


@pytest.fixture
def settings(monkeypatch):
    names = {
        "AZURE_OPENAI_AUTH_MODE": "azure_cli",
        "AZURE_OPENAI_ENDPOINT": "https://chaos-test.openai.azure.com/",
        "AZURE_OPENAI_CHAT_DEPLOYMENT": "chat-test",
        "AZURE_OPENAI_EMBEDDING_DEPLOYMENT": "embed-test",
        "AZURE_OPENAI_TIMEOUT_SECONDS": "4.5",
        "AZURE_OPENAI_MAX_RETRIES": "1",
        "AZURE_OPENAI_MAX_OUTPUT_TOKENS": "256",
    }
    for name, value in names.items():
        monkeypatch.setenv(name, value)
    for name in ("WEBSITE_SITE_NAME", "IDENTITY_ENDPOINT", "IDENTITY_HEADER", "AZURE_OPENAI_MANAGED_IDENTITY_CLIENT_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(ai_service, "_service", None)


@pytest.fixture
def azure(settings, monkeypatch):
    cli = Mock()
    managed_identity = Mock()
    token = Mock(return_value=PRIVATE_TOKEN)
    token_provider = Mock(return_value=token)
    transport = Mock()
    monkeypatch.setattr(ai_service, "AzureCliCredential", cli)
    monkeypatch.setattr(ai_service, "ManagedIdentityCredential", managed_identity)
    monkeypatch.setattr(ai_service, "get_bearer_token_provider", token_provider)
    with httpx.Client(transport=httpx.MockTransport(transport)) as http_client:
        monkeypatch.setattr(ai_service, "DefaultHttpxClient", Mock(return_value=http_client))
        yield transport, token_provider, cli, managed_identity, token


def chat(content=PRIVATE_TEXT, *, finish_reason="stop", refusal=None):
    return httpx.Response(200, json={
        "id": "chat-test-1",
        "object": "chat.completion",
        "created": 1,
        "model": "gpt-4.1-mini",
        "choices": [{
            "index": 0,
            "finish_reason": finish_reason,
            "message": {"role": "assistant", "content": content, "refusal": refusal},
        }],
        "usage": {"prompt_tokens": 9, "completion_tokens": 7, "total_tokens": 16},
    })


def embedding(vector):
    return httpx.Response(200, json={
        "object": "list",
        "model": "text-embedding-3-small",
        "data": [{"object": "embedding", "index": 0, "embedding": vector}],
        "usage": {"prompt_tokens": 7, "total_tokens": 7},
    })


def test_text_uses_v1_deployment_explicit_token_and_bounded_options(azure, caplog, monkeypatch):
    transport, token_provider, cli, managed_identity, _ = azure
    transport.return_value = chat()
    monkeypatch.setenv("OPENAI_API_KEY", "unexpected-api-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://wrong.example")
    caplog.set_level(logging.DEBUG)

    result = get_ai_service().generate_text(
        PRIVATE_TEXT, system="Give one instruction.", max_output_tokens=64,
        correlation_id=INVOCATION_ID,
    )

    assert result == PRIVATE_TEXT
    request = transport.call_args.args[0]
    assert str(request.url) == "https://chaos-test.openai.azure.com/openai/v1/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {PRIVATE_TOKEN}"
    assert request.extensions["timeout"] == dict(connect=4.5, read=4.5, write=4.5, pool=4.5)
    assert json.loads(request.content) == {
        "model": "chat-test",
        "messages": [
            {"role": "system", "content": "Give one instruction."},
            {"role": "user", "content": PRIVATE_TEXT},
        ],
        "max_completion_tokens": 64,
    }
    cli.assert_called_once_with(process_timeout=5)
    managed_identity.assert_not_called()
    token_provider.assert_called_once_with(cli.return_value, "https://ai.azure.com/.default")
    assert f"correlation_id={INVOCATION_ID}" in caplog.text
    assert "outcome=success prompt_tokens=9 completion_tokens=7 total_tokens=16" in caplog.text
    assert PRIVATE_TEXT not in caplog.text
    assert PRIVATE_TOKEN not in caplog.text


def test_structured_output_sends_a_strict_schema_and_returns_the_model(azure):
    transport, *_ = azure
    transport.return_value = chat('{"instruction":"Accent beat one","beats":3}')
    result = get_ai_service().generate_structured("Give a rhythm challenge.", Challenge, temperature=0.2)

    assert result == Challenge(instruction="Accent beat one", beats=3)
    body = json.loads(transport.call_args.args[0].content)
    assert body["max_completion_tokens"] == 256
    assert body["temperature"] == 0.2
    response_format = body["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    schema = response_format["json_schema"]["schema"]
    assert schema["required"] == ["instruction", "beats"]
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize("content", [
    "not JSON",
    '{"instruction":"Accent beat one","beats":"three"}',
    '{"instruction":"Accent beat one","beats":3,"unexpected":true}',
])
def test_invalid_structured_output_is_rejected_without_retry(azure, content, caplog):
    transport, *_ = azure
    transport.return_value = chat(content)
    with pytest.raises(AIResponseError) as caught:
        get_ai_service().generate_structured(PRIVATE_TEXT, Challenge)
    transport.assert_called_once()
    assert content not in str(caught.value)
    assert PRIVATE_TEXT not in caplog.text


def test_embeddings_use_the_embedding_deployment(azure):
    transport, *_ = azure
    transport.return_value = embedding([0.1, -0.3])
    assert get_ai_service().embed_text(PRIVATE_TEXT) == [0.1, -0.3]
    request = transport.call_args.args[0]
    assert request.url.path == "/openai/v1/embeddings"
    assert json.loads(request.content) == {
        "model": "embed-test",
        "input": PRIVATE_TEXT,
        "encoding_format": "float",
    }


@pytest.mark.parametrize(("response", "expected_error"), [
    (lambda: chat("", finish_reason="length"), AIResponseError),
    (lambda: chat(None, finish_reason="content_filter"), AIFilteredError),
    (lambda: chat(None, refusal=PRIVATE_TEXT), AIFilteredError),
    (lambda: chat("  "), AIResponseError),
    (lambda: httpx.Response(200, json={"choices": []}), AIResponseError),
    (lambda: httpx.Response(200, content=b"broken JSON", headers={"Content-Type": "application/json"}), AIResponseError),
    (lambda: httpx.Response(400, json={"error": {"code": "content_filter", "message": PRIVATE_TEXT}}), AIFilteredError),
])
def test_invalid_or_filtered_chat_is_not_retried(azure, response, expected_error):
    transport, *_ = azure
    transport.side_effect = [response(), response()]
    service = get_ai_service()
    with pytest.raises(expected_error):
        service.generate_text(PRIVATE_TEXT)
    with pytest.raises(expected_error):
        service.generate_structured(PRIVATE_TEXT, Challenge)
    assert transport.call_count == 2


@pytest.mark.parametrize("vector", [[], ["bad"], [True]])
def test_invalid_embedding_vectors_are_rejected(azure, vector):
    transport, *_ = azure
    transport.return_value = embedding(vector)
    with pytest.raises(AIResponseError):
        get_ai_service().embed_text(PRIVATE_TEXT)
    transport.assert_called_once()


@pytest.mark.parametrize(("setting", "value"), [
    ("AZURE_OPENAI_ENDPOINT", ""),
    ("AZURE_OPENAI_ENDPOINT", "https://not-an-azure-host.example"),
    ("AZURE_OPENAI_ENDPOINT", "https://example.openai.azure.com:443"),
    ("AZURE_OPENAI_ENDPOINT", "https://openai.azure.com@evil.example"),
    ("AZURE_OPENAI_CHAT_DEPLOYMENT", ""),
    ("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "invalid deployment"),
    ("AZURE_OPENAI_AUTH_MODE", "default"),
    ("AZURE_OPENAI_TIMEOUT_SECONDS", "nan"),
    ("AZURE_OPENAI_MAX_RETRIES", "3"),
    ("AZURE_OPENAI_MAX_OUTPUT_TOKENS", "0"),
])
def test_invalid_settings_fail_before_client_creation(azure, monkeypatch, setting, value):
    monkeypatch.setenv(setting, value)
    with pytest.raises(AIConfigurationError, match=setting):
        get_ai_service()
    ai_service.DefaultHttpxClient.assert_not_called()


def test_managed_identity_uses_the_function_identity_and_never_the_cli(azure, monkeypatch):
    _, token_provider, cli, managed_identity, _ = azure
    client_id = str(INVOCATION_ID)
    monkeypatch.setenv("WEBSITE_SITE_NAME", "chaos-test")
    monkeypatch.setenv("AZURE_OPENAI_AUTH_MODE", "managed_identity")
    monkeypatch.setenv("AZURE_OPENAI_MANAGED_IDENTITY_CLIENT_ID", client_id)
    monkeypatch.setenv("AZURE_CLIENT_ID", "unrelated-client-id")
    monkeypatch.setenv("IDENTITY_ENDPOINT", "http://managed-identity/")
    monkeypatch.setenv("IDENTITY_HEADER", "local-test-only")

    get_ai_service()

    managed_identity.assert_called_once_with(
        client_id=client_id, connection_timeout=4.5, read_timeout=4.5, retry_total=0,
    )
    token_provider.assert_called_once_with(managed_identity.return_value, "https://ai.azure.com/.default")
    cli.assert_not_called()


def test_function_app_does_not_use_cli_or_fall_back_from_managed_identity(azure, monkeypatch):
    _, token_provider, cli, managed_identity, _ = azure
    monkeypatch.setenv("WEBSITE_SITE_NAME", "chaos-test")
    with pytest.raises(AIConfigurationError, match="managed_identity"):
        get_ai_service()
    monkeypatch.setenv("AZURE_OPENAI_AUTH_MODE", "managed_identity")
    with pytest.raises(AIAuthenticationError, match="endpoint"):
        get_ai_service()
    cli.assert_not_called()
    managed_identity.assert_not_called()
    token_provider.assert_not_called()


def test_token_failure_is_sanitized_and_not_retried(azure, caplog):
    transport, *_, token = azure
    token.side_effect = ClientAuthenticationError(message=PRIVATE_TOKEN)
    with pytest.raises(AIAuthenticationError) as caught:
        get_ai_service().generate_text(PRIVATE_TEXT)
    assert token.call_count == 1
    transport.assert_not_called()
    assert PRIVATE_TOKEN not in str(caught.value)
    assert PRIVATE_TOKEN not in caplog.text


@pytest.mark.parametrize(("status", "error"), [
    (401, AIAuthenticationError),
    (403, AIAuthenticationError),
    (404, AIConfigurationError),
    (400, AIRequestError),
])
def test_provider_auth_deployment_and_parameter_errors_are_not_retried(azure, status, error):
    transport, *_ = azure
    transport.return_value = httpx.Response(status, json={"error": {"message": PRIVATE_TEXT}})
    with pytest.raises(error) as caught:
        get_ai_service().generate_text(PRIVATE_TEXT)
    assert PRIVATE_TEXT not in str(caught.value)
    transport.assert_called_once()


def test_timeouts_respect_retry_limit(azure, monkeypatch, caplog):
    transport, *_ = azure
    transport.side_effect = httpx.ReadTimeout("simulated network failure")
    monkeypatch.setenv("AZURE_OPENAI_MAX_RETRIES", "2")
    wait = Mock()
    monkeypatch.setattr(ai_service, "sleep", wait)
    with pytest.raises(AITimeoutError):
        get_ai_service().generate_text(PRIVATE_TEXT)
    assert transport.call_count == 3
    assert 0.5 <= wait.call_args_list[0].args[0] <= 1.0
    assert 1.0 <= wait.call_args_list[1].args[0] <= 2.0
    assert "outcome=timeout" in caplog.text


def test_retryable_rate_limit_honors_azure_delay(azure, monkeypatch, caplog):
    transport, *_ = azure
    transport.side_effect = [httpx.Response(429, headers={"retry-after-ms": "350"}), chat()]
    wait = Mock()
    monkeypatch.setattr(ai_service, "sleep", wait)

    assert get_ai_service().generate_text(PRIVATE_TEXT) == PRIVATE_TEXT
    wait.assert_called_once_with(0.35)
    assert transport.call_count == 2
    assert "ai_rate_limit" in caplog.text and "ai_retry" in caplog.text


def test_long_rate_limit_is_returned_to_the_caller(azure, monkeypatch, caplog):
    transport, *_ = azure
    transport.return_value = httpx.Response(429, headers={"Retry-After": "37"})
    wait = Mock()
    monkeypatch.setattr(ai_service, "sleep", wait)

    with pytest.raises(AIRateLimitError) as raised:
        get_ai_service().embed_text(PRIVATE_TEXT)
    assert raised.value.retry_after == 37
    assert raised.value.retryable
    assert "outcome=rate_limited" in caplog.text
    transport.assert_called_once()
    wait.assert_not_called()


def test_disabled_retries_do_not_repeat_server_errors(azure, monkeypatch):
    transport, *_ = azure
    transport.return_value = httpx.Response(503)
    monkeypatch.setenv("AZURE_OPENAI_MAX_RETRIES", "0")
    with pytest.raises(ai_service.AIUnavailableError):
        get_ai_service().generate_text(PRIVATE_TEXT)
    transport.assert_called_once()


def test_invalid_inputs_are_rejected_before_network_access(azure):
    transport, *_ = azure
    service = get_ai_service()
    with pytest.raises(AIRequestError, match="max_output_tokens"):
        service.generate_text(PRIVATE_TEXT, max_output_tokens=257)
    with pytest.raises(AIRequestError, match="temperature"):
        service.generate_text(PRIVATE_TEXT, temperature=float("nan"))
    with pytest.raises(AIRequestError, match="24000"):
        service.generate_text("x" * 24000, system="x")
    with pytest.raises(AIRequestError, match="8000"):
        service.embed_text("♪" * 2700)
    with pytest.raises(AIRequestError, match="correlation_id"):
        service.embed_text(PRIVATE_TEXT, correlation_id=PRIVATE_TEXT)
    transport.assert_not_called()


def test_lazy_initialization_recovers_and_reuses_the_client_across_threads(azure, monkeypatch):
    _, token_provider, cli, *_ = azure
    cli.assert_not_called()
    with monkeypatch.context() as context:
        context.delenv("AZURE_OPENAI_ENDPOINT")
        with pytest.raises(AIConfigurationError):
            get_ai_service()

    with ThreadPoolExecutor(max_workers=4) as pool:
        services = list(pool.map(lambda _: get_ai_service(), range(8)))
    assert all(service is services[0] for service in services)
    cli.assert_called_once()
    token_provider.assert_called_once()


def test_smoke_checks_make_three_bounded_requests(azure, caplog):
    from ai_smoke import check_ai_deployment

    transport, *_ = azure
    transport.side_effect = [chat("OK"), chat('{"status":"ok"}'), embedding([0.1, -0.3])]
    caplog.set_level(logging.INFO)
    assert check_ai_deployment("text", INVOCATION_ID) == {"status": "ok", "check": "text"}
    assert check_ai_deployment("structured", INVOCATION_ID) == {"status": "ok", "check": "structured"}
    assert check_ai_deployment("embedding", INVOCATION_ID) == {
        "status": "ok",
        "check": "embedding",
        "embedding_dimensions": 2,
    }
    text, structured, embed = [json.loads(call.args[0].content) for call in transport.call_args_list]
    assert (text["model"], text["max_completion_tokens"]) == ("chat-test", 32)
    assert (structured["model"], structured["max_completion_tokens"]) == ("chat-test", 64)
    assert embed["model"] == "embed-test"
    assert caplog.text.count(f"correlation_id={INVOCATION_ID}") == 3


def test_structured_output_can_use_a_longer_bounded_timeout(azure):
    transport, *_ = azure
    transport.return_value = chat('{"instruction":"Hold beat two","beats":4}')
    get_ai_service().generate_structured("Give a rhythm challenge.", Challenge, timeout=40)
    assert set(transport.call_args.args[0].extensions["timeout"].values()) == {40.0}
    assert "timeout" not in json.loads(transport.call_args.args[0].content)
    for value in (0, 61, True, "40"):
        with pytest.raises(AIRequestError):
            get_ai_service().generate_structured("Give a rhythm challenge.", Challenge, timeout=value)
