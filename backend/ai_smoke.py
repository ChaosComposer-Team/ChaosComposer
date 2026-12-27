"""Low-cost probes shared by the opt-in live test and the Function App check."""

from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict

from ai_service import AIResponseError, AIService, get_ai_service


class SmokeResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: str


def check_chat_text(service: AIService, correlation_id: str | UUID) -> None:
    service.generate_text(
        "Reply with OK.", system="Keep the reply short.",
        max_output_tokens=32, correlation_id=correlation_id, feature="smoke_check",
    )


def check_chat_structure(service: AIService, correlation_id: str | UUID) -> None:
    result = service.generate_structured(
        'Set the status field to "ok".', SmokeResult,
        max_output_tokens=64, correlation_id=correlation_id, feature="smoke_check",
    )
    if result.status != "ok":
        raise AIResponseError("The structured smoke response did not match the expected value.")


def check_embedding_deployment(service: AIService, correlation_id: str | UUID) -> int:
    vector = service.embed_text(
        "ChaosComposer connectivity check.", correlation_id=correlation_id, feature="smoke_check",
    )
    return len(vector)


def check_ai_deployment(operation: str, correlation_id: str | UUID | None = None) -> dict:
    correlation_id = correlation_id or uuid4()
    service = get_ai_service()
    result = {"status": "ok", "check": operation}
    if operation == "text":
        check_chat_text(service, correlation_id)
    elif operation == "structured":
        check_chat_structure(service, correlation_id)
    elif operation == "embedding":
        result["embedding_dimensions"] = check_embedding_deployment(service, correlation_id)
    else:
        raise ValueError("Unknown AI smoke check.")
    return result
