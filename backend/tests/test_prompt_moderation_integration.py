"""Admission, revalidation, immutable-slot races and timeout recovery with fake AI."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from threading import Barrier, Event

import pytest

from ai_service import (
    AIAuthenticationError, AIConfigurationError, AIFilteredError, AIRequestError,
    AIResponseError, AIRateLimitError, AITimeoutError, AIUnavailableError,
)
from gameplay_service import (
    FALLBACK_PROMPT, StaleRoomError, execute_start_game, execute_submit_prompt,
    reconcile_room, room_doc_to_game_state, apply_game_state_to_room_doc,
)
from game.lifecycle import reset_game_for_play_again
from game.state import GamePhase
from prompt_moderation import ModerationClassification
from test_gameplay_integration import setup_lobby_room, _make_json_req, FakeSignalROut


@pytest.fixture
def room():
    code, players, tokens, rooms, chains = setup_lobby_room()
    response = execute_start_game(_make_json_req("POST", "/start", tokens["p1"], {"expected_state_version": 0}),
                                  code, FakeSignalROut(), rooms, chains)
    assert response.status_code == 200
    return code, players, tokens, rooms, chains


def submit(room, pid="p1", prompt="A forest", token=None, body=None):
    code, _, tokens, rooms, chains = room
    return execute_submit_prompt(_make_json_req("POST", "/prompts", token if token is not None else tokens[pid],
                                               {"prompt": prompt} if body is None else body),
                                 code, FakeSignalROut(), rooms, chains)


def test_approved_prompt_uses_existing_persistence_and_duplicate_rules(room, moderation_ai):
    assert submit(room).status_code == 200
    chain = room[4].get_chain(room[0], "chain_1")
    assert chain["original_prompt"] == "A forest" and not chain["prompt_automatically_generated"]
    assert room[3].get_room(room[0])["prompt_chain_ids"] == {"p1": "chain_1"}
    assert submit(room).status_code == 200
    assert submit(room, prompt="A genuinely different prompt").status_code == 409
    assert moderation_ai.generate_structured.call_count == 1


def test_rejected_prompt_is_not_stored_or_visible_and_player_can_resubmit(room, moderation_ai):
    before = room[3].get_room(room[0])
    moderation_ai.generate_structured.return_value = ModerationClassification(allowed=False, category="harassment")
    response = submit(room, prompt="private rejected text")
    error = json.loads(response.get_body())
    assert response.status_code == 422 and error["code"] == "prompt_rejected"
    assert "private rejected text" not in response.get_body().decode()
    assert room[4].get_chain(room[0], "chain_1") is None
    assert room[3].get_room(room[0]) == before
    moderation_ai.generate_structured.return_value = ModerationClassification(allowed=True, category="allowed")
    assert submit(room, prompt="A joyful dance").status_code == 200
    assert room[4].get_chain(room[0], "chain_1")["original_prompt"] == "A joyful dance"


@pytest.mark.parametrize("prompt", ["", "  ", "x" * 501, None, True, 42, "bad\x00text", "\ud800"])
def test_invalid_prompt_never_invokes_ai(room, moderation_ai, prompt):
    assert submit(room, prompt=prompt).status_code == 422
    moderation_ai.generate_structured.assert_not_called()


@pytest.mark.parametrize(("token", "body", "status"), [
    ("wrong", {"prompt": "A forest"}, 401), ("", {"prompt": ""}, 401),
    (None, {"prompt": "A forest", "allowed": True}, 422),
])
def test_authentication_and_schema_gates_before_ai(room, moderation_ai, token, body, status):
    assert submit(room, token=token, body=body).status_code == status
    moderation_ai.generate_structured.assert_not_called()


@pytest.mark.parametrize("change", ["roster", "stage", "deadline", "ai_secret"])
def test_ineligible_requests_do_not_invoke_ai(room, moderation_ai, change):
    doc = room[3].get_room(room[0])
    if change == "roster":
        doc["player_order"].remove("p1")
    elif change == "stage":
        doc["state"]["status"] = "composing"
    elif change == "deadline":
        doc["state"]["round_deadline"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    else:
        doc["state"]["game_mode"] = "ai_secret"
    room[3].save_room(doc)
    assert submit(room).status_code in {403, 409}
    moderation_ai.generate_structured.assert_not_called()


@pytest.mark.parametrize("error_type", [AIConfigurationError, AIAuthenticationError, AIRequestError, AIResponseError,
                                        AIUnavailableError, AIRateLimitError, AITimeoutError, AIFilteredError])
def test_ai_failures_never_admit_a_prompt(room, moderation_ai, error_type):
    moderation_ai.generate_structured.side_effect = error_type("private provider details")
    response = submit(room)
    data = json.loads(response.get_body())
    assert response.status_code == (422 if error_type is AIFilteredError else 503)
    assert data["code"] == ("prompt_filtered" if error_type is AIFilteredError else f"prompt_check_{error_type.code}")
    assert "private provider details" not in data["detail"]
    assert room[4].get_chain(room[0], "chain_1") is None
    assert room[3].get_room(room[0])["prompt_chain_ids"] == {}
    assert moderation_ai.generate_structured.call_count == 1


def test_cosmos_retry_does_not_repeat_paid_moderation(room, moderation_ai):
    rooms = room[3]
    save = rooms.save_room
    calls = []
    def conflict_once(doc):
        calls.append(1)
        if len(calls) == 1:
            raise StaleRoomError("Simulated concurrent write")
        save(doc)
    rooms.save_room = conflict_once
    assert submit(room).status_code == 200
    assert len(calls) == 2 and moderation_ai.generate_structured.call_count == 1


def test_concurrent_players_and_exact_duplicate_are_safe(room, moderation_ai):
    # Four independent checks run before admission. The existing immutable slots
    # and ETag reconciliation, rather than inference timing, control progression.
    barrier = Barrier(4)
    allowed = ModerationClassification(allowed=True, category="allowed")
    def check(*args, **kwargs):
        barrier.wait(timeout=10)
        return allowed
    moderation_ai.generate_structured.side_effect = check
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda pid: submit(room, pid=pid, prompt=f"Theme {pid}"), ["p1", "p2", "p3", "p4"]))
    assert [response.status_code for response in responses] == [200] * 4
    doc = room[3].get_room(room[0])
    assert doc["state"]["status"] == "composing" and len(doc["prompt_chain_ids"]) == 4
    assert submit(room, prompt="Theme p1").status_code == 200
    assert moderation_ai.generate_structured.call_count == 4


def test_slow_check_does_not_block_deadline_fallback_or_overwrite_it(room, moderation_ai):
    entered, release = Event(), Event()
    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return ModerationClassification(allowed=True, category="allowed")
    moderation_ai.generate_structured.side_effect = slow
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(submit, room)
        assert entered.wait(5)
        try:
            doc = room[3].get_room(room[0])
            doc["state"]["round_deadline"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            room[3].save_room(doc)
            state, _ = reconcile_room(room[0], room[3], room[4], expired_only=True)
            assert state.status == "composing"
        finally:
            release.set()
        assert future.result(timeout=10).status_code == 409
    assert room[4].get_chain(room[0], "chain_1")["original_prompt"] == FALLBACK_PROMPT


def test_two_identical_checks_for_final_slot_both_recover_the_same_acceptance(room, moderation_ai):
    for pid in ("p2", "p3", "p4"):
        assert submit(room, pid=pid, prompt=f"Theme {pid}").status_code == 200
    barrier = Barrier(2)
    def check(*args, **kwargs):
        barrier.wait(timeout=10)
        return ModerationClassification(allowed=True, category="allowed")
    moderation_ai.generate_structured.side_effect = check
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: submit(room, prompt="The final theme"), range(2)))
    assert [result.status_code for result in results] == [200, 200]
    assert room[3].get_room(room[0])["state"]["status"] == "composing"
    assert room[4].get_chain(room[0], "chain_1")["original_prompt"] == "The final theme"
    assert len(room[4].list_chains_for_session(room[0])) == 4


def test_delayed_decision_is_not_applied_after_play_again(room, moderation_ai):
    def new_match(*args, **kwargs):
        doc = room[3].get_room(room[0])
        game = room_doc_to_game_state(doc)
        game.phase = GamePhase.FINISHED
        reset_game_for_play_again(game, "p1")
        room[3].save_room(apply_game_state_to_room_doc(doc, game))
        return ModerationClassification(allowed=True, category="allowed")
    moderation_ai.generate_structured.side_effect = new_match
    assert submit(room).status_code == 409
    doc = room[3].get_room(room[0])
    assert doc["game_number"] == 2 and doc["state"]["status"] == "lobby"
    assert room[4].get_chain(room[0], "chain_1") is None


def test_player_authentication_is_rechecked_after_ai(room, moderation_ai):
    def revoke(*args, **kwargs):
        doc = room[3].get_room(room[0])
        doc["token_hashes"]["p1"] = "revoked"
        room[3].save_room(doc)
        return ModerationClassification(allowed=True, category="allowed")
    moderation_ai.generate_structured.side_effect = revoke
    assert submit(room).status_code == 401
    assert room[4].get_chain(room[0], "chain_1") is None


def test_outage_has_existing_timeout_recovery_and_trusted_generation_stays_separate(room, moderation_ai):
    moderation_ai.generate_structured.side_effect = AIUnavailableError("offline")
    assert submit(room).status_code == 503
    doc = room[3].get_room(room[0])
    doc["state"]["round_deadline"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    room[3].save_room(doc)
    state, _ = reconcile_room(room[0], room[3], room[4], expired_only=True)
    assert state.status == "composing" and moderation_ai.generate_structured.call_count == 1
    assert all(chain["prompt_automatically_generated"] for chain in room[4].list_chains_for_session(room[0]))
    code, _, tokens, rooms, chains = setup_lobby_room()
    response = execute_start_game(_make_json_req("POST", "/start", tokens["p1"], {
        "expected_state_version": 0, "game_mode": "ai_secret",
    }), code, FakeSignalROut(), rooms, chains, secret_challenge_generator=lambda count, theme: [f"Generated {i}" for i in range(count)])
    assert response.status_code == 200 and moderation_ai.generate_structured.call_count == 1
