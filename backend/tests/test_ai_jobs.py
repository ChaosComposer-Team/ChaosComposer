"""Offline unit tests for the asynchronous AI evaluation job pipeline."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

import ai_job_service
from ai_job_service import AIJobService
from ai_jobs import (
    AIJobConflictError,
    AIJobQueueError,
    AIJobQueueMessage,
    AIJobStaleError,
    JOB_TYPE_GUESS_EVALUATION,
    build_job_id,
)
from ai_service import AIFilteredError, AIRateLimitError
from endgame_ai import project_chain_evaluation
from game.state import GamePhase
from gameplay_service import StaleRoomError
from guess_evaluation import ChainEvaluation, GuessEvaluationInputError, evaluate_chain_guesses


class FakeJobRepo:
    def __init__(self) -> None:
        self.docs: dict[tuple[str, str], dict] = {}
        self._seq = 0

    def _next_etag(self) -> str:
        self._seq += 1
        return f"etag-{self._seq}"

    def create_job(self, doc: dict) -> dict:
        key = (doc["roomId"], doc["id"])
        if key in self.docs:
            raise AIJobConflictError(doc["id"])
        stored = {**deepcopy(doc), "_etag": self._next_etag()}
        self.docs[key] = stored
        return deepcopy(stored)

    def get_job(self, room_id: str, job_id: str) -> dict | None:
        doc = self.docs.get((room_id, job_id))
        return deepcopy(doc) if doc is not None else None

    def replace_job(self, doc: dict, etag: str) -> dict:
        key = (doc["roomId"], doc["id"])
        current = self.docs.get(key)
        if current is None or current["_etag"] != etag:
            raise AIJobStaleError(doc["id"])
        stored = {**deepcopy(doc), "_etag": self._next_etag()}
        self.docs[key] = stored
        return deepcopy(stored)

    def list_unqueued_jobs(self, stale_before_iso: str, limit: int = 25) -> list[dict]:
        matches = [
            deepcopy(doc)
            for doc in self.docs.values()
            if doc.get("status") == "pending"
            and not doc.get("queued_at")
            and doc.get("created_at", "") <= stale_before_iso
        ]
        return matches[:limit]

    def list_jobs_for_room(self, room_id: str, match_id: str | None = None) -> list[dict]:
        return [
            deepcopy(doc)
            for doc in self.docs.values()
            if doc["roomId"] == room_id and (match_id is None or doc["match_id"] == match_id)
        ]


class FakePublisher:
    def __init__(self, *, fail_next: int = 0) -> None:
        self.messages: list[str] = []
        self.fail_next = fail_next

    def send(self, message: AIJobQueueMessage, *, visibility_timeout: int | None = None) -> None:
        if self.fail_next > 0:
            self.fail_next -= 1
            raise AIJobQueueError("Simulated queue outage")
        self.messages.append(message.model_dump_json())


@dataclass
class FakeGame:
    id: str = "ABCD"
    game_number: int = 1
    phase: GamePhase = GamePhase.PROMPT_REVEAL
    player_order: list[str] = field(default_factory=lambda: ["p1", "p2", "p3"])
    chain_ids: list[str] = field(default_factory=lambda: ["c1", "c2"])
    prompt_chain_ids: dict[str, str] = field(default_factory=lambda: {"p1": "c1", "p2": "c2"})
    initial_assignments: dict[str, str] = field(default_factory=lambda: {"p2": "c1", "p3": "c2"})
    host_id: str = "p1"
    state_version: int = 1
    submitted_player_ids: set[str] = field(default_factory=set)
    current_round: int = 1
    total_rounds: int = 1
    round_deadline: str | None = None
    endgame: dict = field(
        default_factory=lambda: {
            "chain_order": ["c1", "c2"],
            "chain_index": 0,
            "tracks": {
                "c1": {"guesses": {"p3": "underwater city"}, "favourites": {}, "ratings": {}},
                "c2": {"guesses": {}, "favourites": {}, "ratings": {}},
            },
        }
    )


class FakeRoomRepo:
    def __init__(self, game: FakeGame) -> None:
        self.rooms = {game.id: {"id": "room", "roomId": game.id, "game": deepcopy(game), "_rev": 1}}
        self.fail_next_save = False

    def get_room(self, code: str) -> dict | None:
        doc = self.rooms.get(code)
        return deepcopy(doc) if doc is not None else None

    def save_room(self, updated: dict) -> None:
        if self.fail_next_save:
            self.fail_next_save = False
            raise StaleRoomError("Simulated ETag conflict")
        code = updated["roomId"]
        if updated["_rev"] != self.rooms[code]["_rev"]:
            raise StaleRoomError("Revision mismatch")
        stored = deepcopy(updated)
        stored["_rev"] += 1
        self.rooms[code] = stored


class FakeChainRepo:
    def __init__(self) -> None:
        self.chains = {
            ("ABCD", "c1"): {"id": "c1", "roomId": "ABCD", "original_prompt": "underwater city"},
            ("ABCD", "c2"): {"id": "c2", "roomId": "ABCD", "original_prompt": "forest rain"},
        }

    def get_chain(self, room_id: str, chain_id: str) -> dict | None:
        return deepcopy(self.chains.get((room_id, chain_id)))


class FakeSignalR:
    def __init__(self) -> None:
        self.payloads: list[str] = []

    def set(self, value: str) -> None:
        self.payloads.append(value)


def _sample_report(match_id: str = "ABCD:g1", chain_id: str = "c1") -> ChainEvaluation:
    return evaluate_chain_guesses(
        "underwater city",
        {"p3": "underwater city"},
        room_id="ABCD",
        match_id=match_id,
        chain_id=chain_id,
        evaluation_job_id=build_job_id(match_id, chain_id, JOB_TYPE_GUESS_EVALUATION),
        correlation_id=uuid4(),
    )


@pytest.fixture
def harness(monkeypatch):
    game = FakeGame()
    job_repo = FakeJobRepo()
    publisher = FakePublisher()
    room_repo = FakeRoomRepo(game)
    chain_repo = FakeChainRepo()
    signalr = FakeSignalR()

    monkeypatch.setattr(ai_job_service, "room_doc_to_game_state", lambda doc: deepcopy(doc["game"]))
    monkeypatch.setattr(
        ai_job_service,
        "apply_game_state_to_room_doc",
        lambda doc, g: {**deepcopy(doc), "game": deepcopy(g)},
    )
    monkeypatch.setattr(
        ai_job_service,
        "build_state_changed_message",
        lambda g, reason: {"reason": reason, "version": g.state_version},
    )
    monkeypatch.setattr(
        ai_job_service,
        "emit_signalr_messages",
        lambda out, events: [out.set(str(e)) for e in events],
    )

    service = AIJobService(
        job_repo=job_repo,
        publisher=publisher,
        room_repo=room_repo,
        chain_repo=chain_repo,
        handlers={JOB_TYPE_GUESS_EVALUATION: lambda ctx: _sample_report(ctx.match_id, ctx.chain_id).model_dump(mode="json")},
    )
    return service, job_repo, publisher, room_repo, signalr


def test_enqueue_deduplicates_and_hides_secrets(harness):
    service, job_repo, publisher, _, _ = harness
    first = service.enqueue_job("ABCD", JOB_TYPE_GUESS_EVALUATION, "ABCD:g1", "c1")
    second = service.enqueue_job("ABCD", JOB_TYPE_GUESS_EVALUATION, "ABCD:g1", "c1")

    assert first["id"] == second["id"]
    assert len(job_repo.docs) == 1
    assert len(publisher.messages) == 1
    assert "underwater" not in publisher.messages[0]
    assert first["queued_at"] is not None


def test_outbox_recovers_when_initial_queue_push_fails(harness):
    service, _, publisher, _, _ = harness
    publisher.fail_next = 1
    t0 = datetime(2026, 12, 27, 16, 0, tzinfo=timezone.utc)

    doc = service.enqueue_job("ABCD", JOB_TYPE_GUESS_EVALUATION, "ABCD:g1", "c1", now=t0)
    assert doc["status"] == "pending"
    assert doc["queued_at"] is None
    assert len(publisher.messages) == 0

    recovered = service.recover_unqueued_jobs(now=t0 + timedelta(seconds=10), min_age_seconds=5)
    assert recovered == 1
    assert len(publisher.messages) == 1
    assert service.get_job("ABCD", doc["id"])["queued_at"] is not None


def test_worker_happy_path_and_idempotent_redelivery(harness):
    service, _, publisher, room_repo, signalr = harness
    calls = 0

    def handler(ctx):
        nonlocal calls
        calls += 1
        return _sample_report(ctx.match_id, ctx.chain_id).model_dump(mode="json")

    service._handlers[JOB_TYPE_GUESS_EVALUATION] = handler
    service.enqueue_job("ABCD", JOB_TYPE_GUESS_EVALUATION, "ABCD:g1", "c1")

    assert service.process_queue_message(publisher.messages[0], signalr_out=signalr) == "completed"
    assert service.process_queue_message(publisher.messages[0], signalr_out=signalr) == "already_terminal"
    assert calls == 1

    saved_game = room_repo.get_room("ABCD")["game"]
    projected = project_chain_evaluation(saved_game, "c1")
    assert projected is not None
    assert projected["status"] == "completed"
    assert projected["results"][0]["score"] == 100
    assert len(signalr.payloads) >= 2


def test_stale_match_does_not_overwrite_play_again_room(harness):
    service, _, publisher, room_repo, _ = harness
    service.enqueue_job("ABCD", JOB_TYPE_GUESS_EVALUATION, "ABCD:g1", "c1")
    room_repo.rooms["ABCD"]["game"].game_number = 2

    assert service.process_queue_message(publisher.messages[0]) == "completed"
    assert "ai_evaluation" not in room_repo.get_room("ABCD")["game"].endgame


def test_retryable_error_resets_to_pending_and_reraises(harness):
    service, _, publisher, _, _ = harness

    def fail_rate_limit(_ctx):
        raise AIRateLimitError("429", retry_after=10)

    service._handlers[JOB_TYPE_GUESS_EVALUATION] = fail_rate_limit
    doc = service.enqueue_job("ABCD", JOB_TYPE_GUESS_EVALUATION, "ABCD:g1", "c1")

    with pytest.raises(AIRateLimitError):
        service.process_queue_message(publisher.messages[0])

    stored = service.get_job("ABCD", doc["id"])
    assert stored["status"] == "pending"
    assert stored["retryable"] is True
    assert stored["error_code"] == "rate_limited"


@pytest.mark.parametrize(
    ("exc", "expected_feature_status"),
    [
        (AIFilteredError("blocked"), "unavailable"),
        (GuessEvaluationInputError("bad secret prompt"), "failed"),
    ],
)
def test_terminal_errors_mark_failed_without_leaking_text(harness, exc, expected_feature_status):
    service, _, publisher, room_repo, _ = harness
    service._handlers[JOB_TYPE_GUESS_EVALUATION] = lambda _ctx: (_ for _ in ()).throw(exc)
    doc = service.enqueue_job("ABCD", JOB_TYPE_GUESS_EVALUATION, "ABCD:g1", "c1")

    assert service.process_queue_message(publisher.messages[0]) == "failed"
    stored = service.get_job("ABCD", doc["id"])
    assert stored["status"] == "failed"
    assert stored["retryable"] is False
    assert "secret prompt" not in (stored["error_detail"] or "")
    entry = room_repo.get_room("ABCD")["game"].endgame["ai_evaluation"]["c1"]
    assert entry["status"] == expected_feature_status
    assert entry["evaluation"] is None


def test_poison_message_unblocks_pending_chain(harness):
    service, _, publisher, room_repo, signalr = harness
    service.schedule_closed_chain_evaluations("ABCD")

    assert room_repo.get_room("ABCD")["game"].endgame["ai_evaluation"]["c1"]["status"] == "pending"
    assert service.handle_poison_message(publisher.messages[0], signalr_out=signalr) == "poisoned"
    assert room_repo.get_room("ABCD")["game"].endgame["ai_evaluation"]["c1"]["status"] == "unavailable"


def test_schedule_skips_unclosed_and_empty_guess_chains(harness):
    service, _, publisher, room_repo, _ = harness
    room_repo.rooms["ABCD"]["game"].phase = GamePhase.FINISHED

    scheduled = service.schedule_closed_chain_evaluations("ABCD")
    assert scheduled == ["c1"]  # c2 has no eligible guesses
    assert len(publisher.messages) == 1
    assert service.schedule_closed_chain_evaluations("ABCD") == []


def test_unexpected_handler_exception_releases_processing_lease(harness):
    service, _, publisher, _, _ = harness

    def boom(_ctx):
        raise RuntimeError("boom")

    service._handlers[JOB_TYPE_GUESS_EVALUATION] = boom
    doc = service.enqueue_job("ABCD", JOB_TYPE_GUESS_EVALUATION, "ABCD:g1", "c1")

    with pytest.raises(RuntimeError, match="boom"):
        service.process_queue_message(publisher.messages[0])

    stored = service.get_job("ABCD", doc["id"])
    assert stored["status"] == "pending"
    assert stored["retryable"] is True
    assert stored["error_code"] == "runtimeerror"