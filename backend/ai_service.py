"""Shared Azure OpenAI client for ChaosComposer Function handlers."""

import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from json import JSONDecodeError
from math import ceil, isfinite
from random import uniform
from threading import Lock
from time import monotonic, sleep
from typing import Literal, TypeVar
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from azure.core.exceptions import ClientAuthenticationError
from azure.identity import AzureCliCredential, ManagedIdentityCredential, get_bearer_token_provider
from openai import (
    APIConnectionError,
    APIResponseValidationError,
    APIStatusError,
    APITimeoutError,
    ContentFilterFinishReasonError,
    DefaultHttpxClient,
    LengthFinishReasonError,
    OpenAI,
    OpenAIError,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.errors import PydanticInvalidForJsonSchema

logger = logging.getLogger(__name__)
_SCHEMA = TypeVar("_SCHEMA", bound=BaseModel)
_RESULT = TypeVar("_RESULT")
_ENDPOINT_HOST = re.compile(r"[a-z0-9][a-z0-9-]*\.(?:openai\.azure\.com|services\.ai\.azure\.com)")
_DEPLOYMENT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_TELEMETRY_LABEL = re.compile(r"[a-z][a-z0-9_]{0,39}")
_TOKEN_SCOPE = "https://ai.azure.com/.default"
_MAX_RETRY_WAIT_SECONDS = 5


class AIError(Exception):
    """Safe operational error. Use the type or code to choose a feature fallback."""

    code = "ai_error"
    retryable = False


class AIConfigurationError(AIError):
    code = "configuration"


class AIAuthenticationError(AIError):
    code = "authentication"


class AIRequestError(AIError):
    code = "request_rejected"


class AIFilteredError(AIError):
    code = "content_filtered"


class AIResponseError(AIError):
    code = "invalid_response"


class AIUnavailableError(AIError):
    code = "unavailable"
    retryable = True

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class AITimeoutError(AIUnavailableError):
    code = "timeout"


class AIRateLimitError(AIUnavailableError):
    code = "rate_limited"


class _EmbeddingItem(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    index: Literal[0]
    embedding: list[float] = Field(min_length=1)


class _EmbeddingUsage(BaseModel):
    prompt_tokens: int | None = None
    total_tokens: int | None = None


class _EmbeddingResponse(BaseModel):
    data: list[_EmbeddingItem] = Field(min_length=1, max_length=1)
    usage: _EmbeddingUsage | None = None


def _required_setting(name: str, pattern: re.Pattern[str] | None = None) -> str:
    value = os.environ.get(name, "").strip()
    if not value or (pattern is not None and not pattern.fullmatch(value)):
        raise AIConfigurationError(f"Set {name} to a valid value.")
    return value


def _number_setting(
    name: str, default: int | float, minimum: int | float, maximum: int | float
) -> int | float:
    try:
        value = type(default)(os.environ.get(name, "").strip() or default)
        if minimum <= value <= maximum:
            return value
    except ValueError:
        pass
    raise AIConfigurationError(f"{name} must be between {minimum} and {maximum}.")


@dataclass(frozen=True)
class _AISettings:
    base_url: str
    chat_deployment: str
    embedding_deployment: str
    auth_mode: str
    managed_identity_client_id: str | None
    timeout: float
    max_retries: int
    max_output_tokens: int

    @classmethod
    def from_env(cls) -> "_AISettings":
        endpoint = _required_setting("AZURE_OPENAI_ENDPOINT")
        try:
            url = urlsplit(endpoint)
            valid_endpoint = (
                url.scheme == "https"
                and _ENDPOINT_HOST.fullmatch(url.netloc.lower())
                and url.path.rstrip("/") in {"", "/openai/v1"}
                and not url.query
                and not url.fragment
            )
        except ValueError:
            valid_endpoint = False
        if not valid_endpoint:
            raise AIConfigurationError("AZURE_OPENAI_ENDPOINT must be an Azure OpenAI HTTPS resource URL.")

        auth_mode = _required_setting("AZURE_OPENAI_AUTH_MODE")
        if auth_mode not in {"azure_cli", "managed_identity"}:
            raise AIConfigurationError("AZURE_OPENAI_AUTH_MODE must be azure_cli or managed_identity.")
        if auth_mode == "azure_cli" and os.environ.get("WEBSITE_SITE_NAME"):
            raise AIConfigurationError("Set AZURE_OPENAI_AUTH_MODE to managed_identity in the Function App.")
        client_id = os.environ.get("AZURE_OPENAI_MANAGED_IDENTITY_CLIENT_ID", "").strip() or None
        if client_id:
            if auth_mode != "managed_identity":
                raise AIConfigurationError("AZURE_OPENAI_MANAGED_IDENTITY_CLIENT_ID requires managed_identity mode.")
            try:
                client_id = str(UUID(client_id))
            except ValueError:
                raise AIConfigurationError("AZURE_OPENAI_MANAGED_IDENTITY_CLIENT_ID must be a UUID.") from None

        return cls(
            base_url=f"https://{url.netloc.lower()}/openai/v1/",
            chat_deployment=_required_setting("AZURE_OPENAI_CHAT_DEPLOYMENT", _DEPLOYMENT_NAME),
            embedding_deployment=_required_setting("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", _DEPLOYMENT_NAME),
            auth_mode=auth_mode,
            managed_identity_client_id=client_id,
            timeout=float(_number_setting("AZURE_OPENAI_TIMEOUT_SECONDS", 15.0, 1, 60)),
            max_retries=int(_number_setting("AZURE_OPENAI_MAX_RETRIES", 1, 0, 2)),
            max_output_tokens=int(_number_setting("AZURE_OPENAI_MAX_OUTPUT_TOKENS", 2048, 1, 8192)),
        )


def _build_client(settings: _AISettings) -> OpenAI:
    # OpenAI DEBUG logs include request bodies. Keep SDK logs above DEBUG even when
    # the Functions worker or OPENAI_LOG enables verbose logging.
    logging.getLogger("openai").setLevel(logging.WARNING)
    if settings.auth_mode == "managed_identity":
        if not (os.environ.get("IDENTITY_ENDPOINT") and os.environ.get("IDENTITY_HEADER")):
            raise AIAuthenticationError("The Function App managed identity endpoint is unavailable.")
        credential = ManagedIdentityCredential(
            client_id=settings.managed_identity_client_id,
            connection_timeout=settings.timeout,
            read_timeout=settings.timeout,
            retry_total=0,
        )
    else:
        credential = AzureCliCredential(process_timeout=ceil(settings.timeout))
    return OpenAI(
        base_url=settings.base_url,
        api_key=get_bearer_token_provider(credential, _TOKEN_SCOPE),
        timeout=settings.timeout,
        max_retries=0,
        http_client=DefaultHttpxClient(follow_redirects=False),
    )


def _server_retry_after(error: APIStatusError) -> float | None:
    headers = error.response.headers
    milliseconds = headers.get("retry-after-ms") or headers.get("x-ms-retry-after-ms")
    seconds = headers.get("retry-after")
    for value, scale in ((milliseconds, 1000), (seconds, 1)):
        if value is not None:
            try:
                delay = float(value) / scale
                if isfinite(delay) and delay >= 0:
                    return delay
            except ValueError:
                pass
    if seconds:
        try:
            retry_at = parsedate_to_datetime(seconds).astimezone(UTC)
            return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            pass
    return None


def _status_error(error: APIStatusError) -> AIError:
    status = error.status_code
    if status in {401, 403}:
        return AIAuthenticationError("Azure OpenAI denied access. Check the selected identity and resource role.")
    if status == 404:
        return AIConfigurationError("Azure OpenAI could not find the endpoint or deployment.")
    if status == 429:
        return AIRateLimitError("Azure OpenAI rate limit reached.", _server_retry_after(error))
    if status == 408:
        return AITimeoutError("Azure OpenAI timed out.", _server_retry_after(error))
    if status in {500, 502, 503, 504}:
        return AIUnavailableError("Azure OpenAI is temporarily unavailable.", _server_retry_after(error))
    if status == 400 and str(error.code).lower() in {"content_filter", "responsibleaipolicyviolation"}:
        return AIFilteredError("Azure OpenAI content policy filtered the request.")
    return AIRequestError("Azure OpenAI rejected the request. Check deployment capabilities and parameters.")


def _prompt_size(value: str, name: str) -> int:
    if not isinstance(value, str) or not value.strip():
        raise AIRequestError(f"{name} must be non-empty text.")
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise AIRequestError(f"{name} must be valid UTF-8 text.") from None


def _message(response):
    choices = getattr(response, "choices", None)
    if not isinstance(choices, list) or len(choices) != 1:
        raise AIResponseError("Azure OpenAI did not return one chat choice.")
    choice = choices[0]
    message = getattr(choice, "message", None)
    if getattr(choice, "finish_reason", None) == "content_filter" or getattr(message, "refusal", None):
        raise AIFilteredError("Azure OpenAI filtered or refused the response.")
    if getattr(choice, "finish_reason", None) != "stop":
        raise AIResponseError("Azure OpenAI did not finish the response. Check the output token budget.")
    return message


def record_ai_fallback(
    feature: str, reason: str | AIError, correlation_id: str | UUID | None = None,
) -> None:
    """Log that a feature served its non-AI fallback. Never raises.

    Pass a constant feature label and the AIError (or its code). Values that do
    not fit the telemetry contract are replaced so free text cannot be logged.
    """
    code = reason.code if isinstance(reason, AIError) else reason
    try:
        correlation = str(UUID(str(correlation_id))) if correlation_id is not None else None
    except ValueError:
        correlation = "invalid"
    logger.warning(
        "ai_fallback feature=%s reason=%s correlation_id=%s",
        _telemetry_label(feature), _telemetry_label(code), correlation,
    )


def _telemetry_label(value: object) -> str:
    return value if isinstance(value, str) and _TELEMETRY_LABEL.fullmatch(value) else "invalid"


class AIService:
    """Perform bounded text, structured output and embedding requests."""

    def __init__(self, settings: _AISettings, client: OpenAI) -> None:
        self._settings = settings
        self._client = client

    def generate_text(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
        temperature: float | None = None,
        correlation_id: str | UUID | None = None,
        feature: str | None = None,
    ) -> str:
        """Return the completed text from the configured chat deployment."""
        options = self._chat_options(prompt, system, max_output_tokens, temperature)

        def validate(response) -> str:
            text = getattr(_message(response), "content", None)
            if not isinstance(text, str) or not text.strip():
                raise AIResponseError("Azure OpenAI returned empty or invalid text.")
            return text

        return self._run(
            "generate_text", self._settings.chat_deployment, correlation_id, feature,
            lambda: self._client.chat.completions.create(**options), validate,
        )

    def generate_structured(
        self,
        prompt: str,
        schema: type[_SCHEMA],
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
        temperature: float | None = None,
        correlation_id: str | UUID | None = None,
        feature: str | None = None,
        timeout: float | None = None,
    ) -> _SCHEMA:
        """Request strict JSON Schema output and return a validated Pydantic model.

        `timeout` replaces the configured seconds per attempt. Use it only in background
        jobs whose longer output cannot finish within the interactive default.
        """
        if not isinstance(schema, type) or not issubclass(schema, BaseModel):
            raise AIRequestError("Structured output requires a Pydantic BaseModel class.")
        options = self._chat_options(prompt, system, max_output_tokens, temperature)
        if timeout is not None:
            if type(timeout) not in {int, float} or not 1 <= timeout <= 60:
                raise AIRequestError("timeout must be a number of seconds from 1 to 60.")
            options["timeout"] = float(timeout)

        def request():
            try:
                return self._client.chat.completions.parse(**options, response_format=schema)
            except (AttributeError, TypeError):
                # The SDK parser expects a chat envelope before it can validate the schema.
                raise AIResponseError("Azure OpenAI returned a malformed chat response.") from None

        def validate(response) -> _SCHEMA:
            parsed = getattr(_message(response), "parsed", None)
            if not isinstance(parsed, schema):
                raise AIResponseError("Azure OpenAI returned no validated structured output.")
            return parsed

        return self._run(
            "generate_structured", self._settings.chat_deployment, correlation_id, feature,
            request, validate,
        )

    def embed_text(
        self, text: str, *, correlation_id: str | UUID | None = None, feature: str | None = None,
    ) -> list[float]:
        """Return one embedding from the configured embedding deployment."""
        if _prompt_size(text, "Embedding input") > 8000:
            raise AIRequestError("Embedding input must be at most 8000 UTF-8 bytes.")
        deployment = self._settings.embedding_deployment

        def request() -> _EmbeddingResponse:
            # Validate raw values before the SDK can coerce strings or booleans to floats.
            response = self._client.embeddings.with_raw_response.create(
                model=deployment, input=text, encoding_format="float",
            )
            return _EmbeddingResponse.model_validate_json(response.http_response.content)

        return self._run(
            "embed_text", deployment, correlation_id, feature,
            request, lambda response: response.data[0].embedding,
        )

    def _chat_options(self, prompt, system, max_output_tokens, temperature) -> dict:
        size = _prompt_size(prompt, "Prompt")
        messages = []
        if system is not None:
            size += _prompt_size(system, "System instructions")
            messages.append({"role": "system", "content": system})
        if size > 24000:
            raise AIRequestError("Prompt and system instructions must fit within 24000 UTF-8 bytes.")
        messages.append({"role": "user", "content": prompt})

        ceiling = self._settings.max_output_tokens
        tokens = min(512, ceiling) if max_output_tokens is None else max_output_tokens
        if type(tokens) is not int or not 1 <= tokens <= ceiling:
            raise AIRequestError(f"max_output_tokens must be an integer from 1 to {ceiling}.")
        options = {
            "model": self._settings.chat_deployment,
            "messages": messages,
            "max_completion_tokens": tokens,
        }
        if temperature is not None:
            if type(temperature) not in {int, float} or not 0 <= temperature <= 2:
                raise AIRequestError("temperature must be a number between 0 and 2.")
            options["temperature"] = temperature
        return options

    def _run(
        self,
        operation: str,
        deployment: str,
        correlation_id: str | UUID | None,
        feature: str | None,
        request: Callable,
        validate: Callable[..., _RESULT],
    ) -> _RESULT:
        try:
            correlation_id = str(UUID(str(correlation_id))) if correlation_id is not None else str(uuid4())
        except ValueError:
            raise AIRequestError("correlation_id must be a UUID.") from None
        if feature is None:
            feature = "unspecified"
        elif _telemetry_label(feature) != feature:
            raise AIRequestError("feature must be a short lowercase label such as prompt_suggestions.")
        context = (operation, deployment, correlation_id, feature)
        started = monotonic()

        for attempt in range(1, self._settings.max_retries + 2):
            can_retry = True
            usage = None
            try:
                response = request()
                usage = getattr(response, "usage", None)
                result = validate(response)
            except AIError as exc:
                error = exc
            except ClientAuthenticationError:
                error = AIAuthenticationError(
                    "Could not get an Azure OpenAI token. Check the Function App identity or local az login."
                )
            except APITimeoutError:
                error = AITimeoutError("Azure OpenAI timed out.")
            except APIConnectionError:
                error = AIUnavailableError("Could not reach Azure OpenAI.")
            except APIStatusError as exc:
                error = _status_error(exc)
                can_retry = exc.response.headers.get("x-should-retry") != "false"
            except ContentFilterFinishReasonError:
                error = AIFilteredError("Azure OpenAI filtered the response.")
            except LengthFinishReasonError as exc:
                usage = getattr(exc.completion, "usage", None)
                error = AIResponseError("Azure OpenAI reached the output token limit.")
            except (APIResponseValidationError, JSONDecodeError, ValidationError):
                error = AIResponseError("Azure OpenAI returned a response that failed validation.")
            except PydanticInvalidForJsonSchema:
                error = AIRequestError("The Pydantic model cannot be represented as JSON Schema.")
            except OpenAIError:
                error = AIRequestError("The OpenAI SDK could not complete the request.")
            else:
                self._log_outcome(logging.INFO, context, attempt, started, usage, "success")
                return result

            if isinstance(error, AIRateLimitError):
                logger.warning(
                    "ai_rate_limit operation=%s deployment=%s correlation_id=%s feature=%s attempt=%d retry_after=%s",
                    *context, attempt, error.retry_after,
                )
            if isinstance(error, AIUnavailableError) and can_retry and attempt <= self._settings.max_retries:
                delay = error.retry_after
                if delay is None:
                    delay = uniform(0.5, 1.0) * 2 ** (attempt - 1)
                if delay <= _MAX_RETRY_WAIT_SECONDS:
                    logger.warning(
                        "ai_retry operation=%s deployment=%s correlation_id=%s feature=%s attempt=%d reason=%s delay=%.2f",
                        *context, attempt, error.code, delay,
                    )
                    sleep(delay)
                    continue

            self._log_outcome(logging.WARNING, context, attempt, started, usage, error.code)
            raise error from None

    @staticmethod
    def _log_outcome(level, context, attempt, started, usage, outcome) -> None:
        counts = tuple(getattr(usage, field, None) for field in (
            "prompt_tokens", "completion_tokens", "total_tokens",
        )) + (getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", None),)
        logger.log(
            level,
            "ai_request operation=%s deployment=%s correlation_id=%s feature=%s attempts=%d "
            "duration_ms=%.0f outcome=%s prompt_tokens=%s completion_tokens=%s total_tokens=%s cached_tokens=%s",
            *context, attempt, (monotonic() - started) * 1000, outcome,
            *(count if type(count) is int else None for count in counts),
        )


_service: AIService | None = None
_service_lock = Lock()


def get_ai_service() -> AIService:
    """Initialise the process-local service on first use and reuse its client."""
    global _service
    with _service_lock:
        if _service is None:
            try:
                settings = _AISettings.from_env()
                _service = AIService(settings, _build_client(settings))
            except AIError as exc:
                logger.warning("ai_initialization outcome=%s", exc.code)
                raise
        return _service
