"""Shared contracts and models for asynchronous AI evaluation jobs."""

from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_AI_QUEUE_NAME = "ai-evaluation-jobs"
DEFAULT_AI_POISON_QUEUE_NAME = "ai-evaluation-jobs-poison"

JOB_TYPE_GUESS_EVALUATION = "guess_evaluation"

AIJobStatus = Literal["pending", "processing", "completed", "failed"]


class AIJobError(Exception):
    """Base error for AI job persistence and queue operations."""


class AIJobConflictError(AIJobError):
    """Raised when a job with the same deterministic ID already exists."""


class AIJobStaleError(AIJobError):
    """Raised when an ETag conditional update fails due to concurrent modification."""


class AIJobQueueError(AIJobError):
    """Raised when Azure Queue Storage cannot accept a message."""


class AIJobRetryableError(AIJobError):
    """Signals the Azure Functions queue trigger to retry delivery."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class AIJobQueueMessage(BaseModel):
    """Minimal queue payload. Never include secret prompts, guesses, or tokens."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: str = Field(min_length=1)
    room_id: str = Field(min_length=1)
    job_type: str = Field(min_length=1)


class AIJobRecord(BaseModel):
    """Internal Cosmos DB document stored in the room partition (type='ai_job')."""

    model_config = ConfigDict(extra="ignore")

    id: str
    roomId: str
    type: Literal["ai_job"] = "ai_job"
    job_type: str
    match_id: str
    chain_id: str
    status: AIJobStatus = "pending"
    attempt_count: int = 0
    payload: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] | None = None
    error_code: str | None = None
    error_detail: str | None = None
    retryable: bool = False
    created_at: str
    updated_at: str
    queued_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None


def build_job_id(match_id: str, chain_id: str, job_type: str) -> str:
    """Return a deterministic, Cosmos-safe job ID for idempotent deduplication."""
    for value in (match_id, chain_id, job_type):
        if any(ch in value for ch in ("/", "\\", "?", "#")):
            raise ValueError(f"Invalid Cosmos ID character in {value!r}.")
    return f"aijob:{match_id}:{chain_id}:{job_type}"


class AIJobRepository(Protocol):
    def create_job(self, doc: dict[str, Any]) -> dict[str, Any]: ...
    def get_job(self, room_id: str, job_id: str) -> dict[str, Any] | None: ...
    def replace_job(self, doc: dict[str, Any], etag: str) -> dict[str, Any]: ...
    def list_unqueued_jobs(self, stale_before_iso: str, limit: int = 25) -> list[dict[str, Any]]: ...
    def list_jobs_for_room(self, room_id: str, match_id: str | None = None) -> list[dict[str, Any]]: ...


class AIJobQueuePublisher(Protocol):
    def send(self, message: AIJobQueueMessage, *, visibility_timeout: int | None = None) -> None: ...