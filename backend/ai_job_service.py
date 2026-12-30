"""Orchestration, worker execution, and failure recovery for async AI jobs."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import ValidationError

from ai_job_store import get_ai_job_publisher, get_ai_job_repository
from ai_jobs import (
    AIJobConflictError,
    AIJobQueueError,
    AIJobQueueMessage,
    AIJobQueuePublisher,
    AIJobRecord,
    AIJobRepository,
    AIJobRetryableError,
    AIJobStaleError,
    JOB_TYPE_GUESS_EVALUATION,
    build_job_id,
)
from ai_service import (
    AIAuthenticationError,
    AIConfigurationError,
    AIError,
    AIFilteredError,
    AIResponseError,
    AIUnavailableError,
)
from endgame_ai import (
    AIStatus,
    ChainAIRecord,
    _stage_allows,
    eligible_submissions,
    evaluate_closed_chain,
    match_id as build_match_id,
)
from game.ending import ENDGAME_PHASES
from game.realtime import build_state_changed_message, emit_signalr_messages
from game.state import GamePhase
from gameplay_service import (
    StaleRoomError,
    apply_game_state_to_room_doc,
    get_room_repository as get_gameplay_room_repository,
    room_doc_to_game_state,
)
from guess_evaluation import ChainEvaluation, GuessEvaluationInputError
from pattern_store import CosmosStoreError, get_chain_repository

logger = logging.getLogger(__name__)

_DEFAULT_LEASE_SECONDS = 60
_STATUS_RANK: dict[AIStatus, int] = {
    "not_requested": 0,
    "pending": 1,
    "processing": 2,
    "failed": 3,
    "unavailable": 3,
    "completed": 4,
}
_UNAVAILABLE_AI_ERRORS = (
    AIConfigurationError,
    AIAuthenticationError,
    AIFilteredError,
    AIResponseError,
)


@dataclass(frozen=True)
class AIJobContext:
    job_id: str
    room_id: str
    job_type: str
    match_id: str
    chain_id: str
    payload: dict[str, Any]
    correlation_id: str
    room_repo: Any
    chain_repo: Any
    ai_service: Any = None
    attempt: int = 1


AIJobHandler = Callable[[AIJobContext], dict[str, Any]]
AIJobFailureHook = Callable[[AIJobContext], None]


def _utc_now(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _handle_guess_evaluation(ctx: AIJobContext) -> dict[str, Any]:
    room_doc = ctx.room_repo.get_room(ctx.room_id)
    if room_doc is None:
        raise GuessEvaluationInputError("Room no longer exists.")
    game = room_doc_to_game_state(room_doc)
    if build_match_id(game) != ctx.match_id:
        raise GuessEvaluationInputError("Match has already advanced.")
    chain = ctx.chain_repo.get_chain(ctx.room_id, ctx.chain_id)
    if chain is None:
        raise GuessEvaluationInputError("Chain document is missing.")
    report = evaluate_closed_chain(
        game,
        chain,
        ctx.chain_id,
        ctx.ai_service,
        correlation_id=ctx.correlation_id,
        evaluation_job_id=ctx.job_id,
    )
    return report.model_dump(mode="json")


_REGISTERED_HANDLERS: dict[str, AIJobHandler] = {
    JOB_TYPE_GUESS_EVALUATION: _handle_guess_evaluation,
}


_FAILURE_HOOKS: dict[str, AIJobFailureHook] = {}


def register_ai_job_handler(
    job_type: str, handler: AIJobHandler, *, on_failure: AIJobFailureHook | None = None,
) -> None:
    """Register a background handler for a job type (e.g. 'musical_evolution').

    `on_failure` runs once a job has failed for good, including from the poison queue.
    """
    _REGISTERED_HANDLERS[job_type] = handler
    if on_failure is not None:
        _FAILURE_HOOKS[job_type] = on_failure


class AIJobService:
    """Coordinates deduplicated job creation, outbox dispatch, and queue processing."""

    def __init__(
        self,
        job_repo: AIJobRepository,
        publisher: AIJobQueuePublisher,
        room_repo: Any,
        chain_repo: Any,
        *,
        handlers: dict[str, AIJobHandler] | None = None,
        ai_service: Any = None,
        lease_seconds: int = _DEFAULT_LEASE_SECONDS,
    ) -> None:
        self._job_repo = job_repo
        self._publisher = publisher
        self._room_repo = room_repo
        self._chain_repo = chain_repo
        self._handlers = handlers if handlers is not None else _REGISTERED_HANDLERS
        self._ai_service = ai_service
        self._lease_seconds = lease_seconds

    def get_job(self, room_id: str, job_id: str) -> dict[str, Any] | None:
        return self._job_repo.get_job(room_id, job_id)

    def enqueue_job(
        self,
        room_id: str,
        job_type: str,
        match_id: str,
        chain_id: str,
        payload: dict[str, Any] | None = None,
        *,
        now: datetime | None = None,
        revision: str | None = None,
    ) -> dict[str, Any]:
        """Create a deduplicated job doc in Cosmos, then push its reference to the queue."""
        ts = _utc_now(now).isoformat()
        job_id = build_job_id(match_id, chain_id, job_type, revision)
        record = AIJobRecord(
            id=job_id,
            roomId=room_id,
            job_type=job_type,
            match_id=match_id,
            chain_id=chain_id,
            status="pending",
            payload=dict(payload or {}),
            created_at=ts,
            updated_at=ts,
            queued_at=None,
        ).model_dump(mode="json")

        try:
            doc = self._job_repo.create_job(record)
        except AIJobConflictError:
            existing = self._job_repo.get_job(room_id, job_id)
            if existing is None:
                raise
            if existing.get("status") == "pending" and not existing.get("queued_at"):
                return self._dispatch(existing, now=now)
            return existing

        return self._dispatch(doc, now=now)

    def _dispatch(
        self,
        doc: dict[str, Any],
        *,
        now: datetime | None = None,
        visibility_timeout: int | None = None,
    ) -> dict[str, Any]:
        message = AIJobQueueMessage(
            job_id=doc["id"],
            room_id=doc["roomId"],
            job_type=doc["job_type"],
        )
        try:
            self._publisher.send(message, visibility_timeout=visibility_timeout)
        except AIJobQueueError as exc:
            logger.warning("Queue push deferred for job_type=%s (%s).", doc.get("job_type"), type(exc).__name__)
            return doc

        ts = _utc_now(now).isoformat()
        updated = {**doc, "queued_at": ts, "updated_at": ts}
        etag = doc.get("_etag")
        if not etag:
            return updated
        try:
            return self._job_repo.replace_job(updated, etag)
        except (AIJobStaleError, CosmosStoreError):
            # Message is already in the queue; worker idempotency handles duplicates.
            return doc

    def recover_unqueued_jobs(
        self,
        *,
        now: datetime | None = None,
        min_age_seconds: int = 5,
        limit: int = 25,
    ) -> int:
        """Outbox sweep: re-enqueue pending jobs saved to Cosmos without a queued_at timestamp."""
        current = _utc_now(now)
        cutoff = (current - timedelta(seconds=min_age_seconds)).isoformat()
        dispatched = 0
        for doc in self._job_repo.list_unqueued_jobs(cutoff, limit=limit):
            result = self._dispatch(doc, now=current)
            if result.get("queued_at"):
                dispatched += 1
        return dispatched

    def schedule_closed_chain_evaluations(
        self,
        session_code: str,
        room_repo: Any | None = None,
        *,
        now: datetime | None = None,
        signalr_out: Any = None,
    ) -> list[str]:
        """Enqueue guess_evaluation jobs for any closed chain with eligible guesses."""
        repo = room_repo or self._room_repo
        room_doc = repo.get_room(session_code)
        if room_doc is None:
            return []
        game = room_doc_to_game_state(room_doc)
        if game.phase not in ENDGAME_PHASES | {GamePhase.FINISHED} or not game.endgame:
            return []

        current_match_id = build_match_id(game)
        existing_records = game.endgame.get("ai_evaluation")
        if not isinstance(existing_records, dict):
            existing_records = {}

        scheduled: list[str] = []
        for cid in game.endgame.get("chain_order", []):
            if cid in existing_records:
                continue
            if not _stage_allows(game, cid, revealed=False):
                continue
            if not eligible_submissions(game, cid):
                continue

            self.enqueue_job(
                game.id,
                JOB_TYPE_GUESS_EVALUATION,
                current_match_id,
                cid,
                payload={},
                now=now,
            )
            self._update_chain_ai_record(
                session_code,
                current_match_id,
                cid,
                status="pending",
                evaluation=None,
                room_repo=repo,
                signalr_out=signalr_out,
            )
            scheduled.append(cid)

        return scheduled

    def process_queue_message(
        self,
        raw_body: str | bytes,
        *,
        correlation_id: str | None = None,
        now: datetime | None = None,
        signalr_out: Any = None,
    ) -> str:
        """Process a single message from the main AI evaluation queue."""
        current = _utc_now(now)
        text = raw_body.decode("utf-8") if isinstance(raw_body, bytes) else raw_body
        try:
            message = AIJobQueueMessage.model_validate_json(text)
        except ValidationError:
            logger.warning("Dropping malformed AI job queue message.")
            return "invalid_message"

        doc = self._job_repo.get_job(message.room_id, message.job_id)
        if doc is None:
            logger.warning("AI job not found for job_type=%s.", message.job_type)
            return "missing"

        status = doc.get("status")
        if status in {"completed", "failed"}:
            return "already_terminal"

        if status == "processing":
            started_raw = doc.get("started_at")
            if started_raw:
                try:
                    started_at = datetime.fromisoformat(started_raw)
                    if (current - started_at).total_seconds() < self._lease_seconds:
                        raise AIJobRetryableError("Job is currently leased by another worker.")
                except ValueError:
                    pass

        ts = current.isoformat()
        claimed_doc = {
            **doc,
            "status": "processing",
            "attempt_count": int(doc.get("attempt_count", 0)) + 1,
            "started_at": ts,
            "updated_at": ts,
        }
        try:
            doc = self._job_repo.replace_job(claimed_doc, doc["_etag"])
        except AIJobStaleError:
            return "contention"

        if doc["job_type"] == JOB_TYPE_GUESS_EVALUATION:
            self._update_chain_ai_record(
                doc["roomId"],
                doc["match_id"],
                doc["chain_id"],
                status="processing",
                evaluation=None,
                signalr_out=signalr_out,
            )

        handler = self._handlers.get(doc["job_type"])
        if handler is None:
            self._mark_terminal_failure(
                doc,
                error_code="unknown_job_type",
                error_detail=f"No handler registered for {doc['job_type']}.",
                feature_status="failed",
                now=current,
                signalr_out=signalr_out,
            )
            return "failed"

        ctx = self._context(doc, correlation_id)

        try:
            result = handler(ctx)
        except (AIUnavailableError, CosmosStoreError, AIJobRetryableError) as exc:
            retry_after = getattr(exc, "retry_after", None)
            code = getattr(exc, "code", type(exc).__name__.lower())
            self._mark_retryable_failure(doc, error_code=code, retry_after=retry_after, now=current)
            raise
        except _UNAVAILABLE_AI_ERRORS as exc:
            self._mark_terminal_failure(
                doc,
                error_code=exc.code,
                error_detail=type(exc).__name__,
                feature_status="unavailable",
                now=current,
                signalr_out=signalr_out,
            )
            return "failed"
        except (GuessEvaluationInputError, AIError, ValidationError, ValueError) as exc:
            code = getattr(exc, "code", type(exc).__name__.lower())
            self._mark_terminal_failure(
                doc,
                error_code=code,
                error_detail=type(exc).__name__,
                feature_status="failed",
                now=current,
                signalr_out=signalr_out,
            )
            return "failed"
        except Exception as exc:
            self._mark_retryable_failure(doc, error_code=type(exc).__name__.lower(), retry_after=None, now=current)
            raise

        done_ts = _utc_now(now).isoformat()
        completed_doc = {
            **doc,
            "status": "completed",
            "result": result,
            "error_code": None,
            "error_detail": None,
            "retryable": False,
            "updated_at": done_ts,
            "completed_at": done_ts,
        }
        try:
            self._job_repo.replace_job(completed_doc, doc["_etag"])
        except AIJobStaleError:
            return "contention"

        if doc["job_type"] == JOB_TYPE_GUESS_EVALUATION:
            evaluation = ChainEvaluation.model_validate(result)
            self._update_chain_ai_record(
                doc["roomId"],
                doc["match_id"],
                doc["chain_id"],
                status="completed",
                evaluation=evaluation,
                signalr_out=signalr_out,
            )

        return "completed"

    def _context(self, doc: dict[str, Any], correlation_id: str | None = None) -> AIJobContext:
        return AIJobContext(
            job_id=doc["id"],
            room_id=doc["roomId"],
            job_type=doc["job_type"],
            match_id=doc["match_id"],
            chain_id=doc["chain_id"],
            payload=dict(doc.get("payload") or {}),
            correlation_id=correlation_id or str(uuid4()),
            room_repo=self._room_repo,
            chain_repo=self._chain_repo,
            ai_service=self._ai_service,
            attempt=max(1, int(doc.get("attempt_count", 1))),
        )

    def handle_poison_message(
        self,
        raw_body: str | bytes,
        *,
        now: datetime | None = None,
        signalr_out: Any = None,
    ) -> str:
        """Mark permanently failed messages from the poison queue so clients never stay pending."""
        current = _utc_now(now)
        text = raw_body.decode("utf-8") if isinstance(raw_body, bytes) else raw_body
        try:
            message = AIJobQueueMessage.model_validate_json(text)
        except ValidationError:
            logger.warning("Dropping malformed message from AI poison queue.")
            return "invalid_message"

        doc = self._job_repo.get_job(message.room_id, message.job_id)
        if doc is None:
            return "missing"
        if doc.get("status") in {"completed", "failed"}:
            return "already_terminal"

        self._mark_terminal_failure(
            doc,
            error_code="max_retries_exceeded",
            error_detail="Moved to poison queue after exhausting retries.",
            feature_status="unavailable",
            now=current,
            signalr_out=signalr_out,
        )
        return "poisoned"

    def _mark_retryable_failure(
        self,
        doc: dict[str, Any],
        *,
        error_code: str,
        retry_after: float | None,
        now: datetime,
    ) -> None:
        detail = f"{error_code}" if retry_after is None else f"{error_code} (retry_after={retry_after}s)"
        updated = {
            **doc,
            "status": "pending",
            "error_code": error_code,
            "error_detail": detail,
            "retryable": True,
            "updated_at": now.isoformat(),
        }
        try:
            self._job_repo.replace_job(updated, doc["_etag"])
        except (AIJobStaleError, CosmosStoreError):
            logger.warning("Could not persist retryable status for job_type=%s.", doc.get("job_type"))

    def _mark_terminal_failure(
        self,
        doc: dict[str, Any],
        *,
        error_code: str,
        error_detail: str,
        feature_status: Literal["failed", "unavailable"],
        now: datetime,
        signalr_out: Any = None,
    ) -> None:
        ts = now.isoformat()
        updated = {
            **doc,
            "status": "failed",
            "error_code": error_code,
            "error_detail": error_detail,
            "retryable": False,
            "updated_at": ts,
            "completed_at": ts,
        }
        try:
            self._job_repo.replace_job(updated, doc["_etag"])
        except (AIJobStaleError, CosmosStoreError):
            logger.warning("Could not persist terminal failure for job_type=%s.", doc.get("job_type"))

        if doc["job_type"] == JOB_TYPE_GUESS_EVALUATION:
            self._update_chain_ai_record(
                doc["roomId"],
                doc["match_id"],
                doc["chain_id"],
                status=feature_status,
                evaluation=None,
                signalr_out=signalr_out,
            )
        hook = _FAILURE_HOOKS.get(doc["job_type"])
        if hook is not None:
            try:
                hook(self._context(doc))
            except Exception as exc:
                logger.warning("AI job failure hook did not complete (%s).", type(exc).__name__)

    def _update_chain_ai_record(
        self,
        room_id: str,
        expected_match_id: str,
        chain_id: str,
        *,
        status: AIStatus,
        evaluation: ChainEvaluation | None,
        room_repo: Any | None = None,
        signalr_out: Any = None,
    ) -> bool:
        repo = room_repo or self._room_repo
        record = ChainAIRecord(
            match_id=expected_match_id,
            chain_id=chain_id,
            status=status,
            evaluation=evaluation,
        ).model_dump(mode="json")

        for attempt in range(8):
            room_doc = repo.get_room(room_id)
            if room_doc is None:
                return False
            game = room_doc_to_game_state(room_doc)
            if not game.endgame or build_match_id(game) != expected_match_id:
                return False
            if chain_id not in game.endgame.get("tracks", {}):
                return False

            ai_map = game.endgame.get("ai_evaluation")
            if not isinstance(ai_map, dict):
                ai_map = {}
                game.endgame["ai_evaluation"] = ai_map

            current_entry = ai_map.get(chain_id)
            if isinstance(current_entry, dict):
                current_status = current_entry.get("status", "not_requested")
                if _STATUS_RANK.get(current_status, 0) >= _STATUS_RANK.get(status, 0):
                    return False

            ai_map[chain_id] = record
            game.state_version += 1
            updated = apply_game_state_to_room_doc(room_doc, game)
            try:
                repo.save_room(updated)
            except StaleRoomError:
                if attempt == 7:
                    raise
                continue
            if signalr_out is not None:
                emit_signalr_messages(signalr_out, [build_state_changed_message(game, "ending_updated")])
            return True
        return False


def get_ai_job_service() -> AIJobService:
    return AIJobService(
        job_repo=get_ai_job_repository(),
        publisher=get_ai_job_publisher(),
        room_repo=get_gameplay_room_repository(),
        chain_repo=get_chain_repository(),
    )


def enqueue_ai_job(
    room_id: str,
    job_type: str,
    match_id: str,
    chain_id: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Shared backend helper for scheduling a background AI job."""
    return get_ai_job_service().enqueue_job(room_id, job_type, match_id, chain_id, payload)


def get_ai_job(room_id: str, job_id: str) -> dict[str, Any] | None:
    """Shared backend helper for reading an internal AI job document."""
    return get_ai_job_service().get_job(room_id, job_id)