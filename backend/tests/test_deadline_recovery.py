from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import Mock
import json

import azure.functions as func
import pytest

from gameplay_service import (
    FALLBACK_PROMPT, CosmosRoomRepository, execute_get_assignment, execute_reveal, execute_start_game,
    execute_submit_pattern, execute_submit_prompt, reconcile_room,
)
from pattern_store import CosmosUnavailableError
from test_gameplay_integration import FakeSignalROut, _make_json_req, setup_lobby_room
from ending_helpers import finish_by_deadlines


def start_room():
    code, players, tokens, rooms, chains = setup_lobby_room()
    result = execute_start_game(_make_json_req("POST", "/start", tokens["p1"], {"expected_state_version": 0}), code, FakeSignalROut(), rooms)
    assert result.status_code == 200
    return code, players, tokens, rooms, chains


def expire(rooms, code):
    now = datetime.now(timezone.utc)
    doc = rooms.get_room(code)
    doc["state"]["round_deadline"] = (now - timedelta(seconds=1)).isoformat()
    rooms.save_room(doc)
    return now


def prompt(code, token, text, rooms, chains):
    return execute_submit_prompt(_make_json_req("POST", "/prompts", token, {"prompt": text}), code, FakeSignalROut(), rooms, chains)


def assignment(code, token, rooms, chains):
    return execute_get_assignment(func.HttpRequest(method="GET", url="/assignment", body=b"", headers={"X-Player-Token": token}), code, rooms, chains)


def reveal(code, token, rooms, chains):
    return execute_reveal(func.HttpRequest(method="GET", url="/reveal", body=b"", headers={"X-Player-Token": token}), code, rooms, chains)


def pattern(assignment_data, token, code, rooms, chains):
    return execute_submit_pattern(_make_json_req("POST", "/submissions", token, {
        "chain_id": assignment_data["chain_id"], "expected_round": assignment_data["round"],
        "submission_id": "genuine-test-pattern", "pattern": {"tempo": 145, "tracks": [{"instrument": "kick", "steps": [True] + [False] * 15}]},
    }), code, FakeSignalROut(), rooms, chains)


def test_missed_prompts_and_rounds_finish_with_complete_attributed_history():
    code, _, tokens, rooms, chains = start_room()
    assert prompt(code, tokens["p1"], "Genuine theme", rooms, chains).status_code == 200
    assert assignment(code, tokens["p2"], rooms, chains).status_code == 409
    assert prompt(code, "wrong-token", "intrusion", rooms, chains).status_code == 401
    now = expire(rooms, code)
    assert prompt(code, tokens["p2"], "Too late", rooms, chains).status_code == 409
    state, events = reconcile_room(code, rooms, chains, expired_only=True, now=now)
    assert state.current_round == 1
    assert state.round_deadline > now
    assert state.prompted_player_ids == ["p1", "p2", "p3", "p4"]
    assert "Genuine theme" not in state.model_dump_json() + json.dumps(events)
    assert prompt(code, tokens["p2"], FALLBACK_PROMPT, rooms, chains).status_code == 409
    assert prompt(code, tokens["p1"], "Genuine theme", rooms, chains).status_code == 200
    first = chains.get_chain(code, "chain_1")
    assert first["original_prompt"] == "Genuine theme"
    assert not first["prompt_automatically_generated"]
    assert all(chains.get_chain(code, f"chain_{i}")["prompt_automatically_generated"] for i in range(2, 5))
    assert reveal(code, tokens["p1"], rooms, chains).status_code == 409

    a = json.loads(assignment(code, tokens["p1"], rooms, chains).get_body())["assignment"]
    assert a["chain_id"] == "chain_2" and a["prompt"] == FALLBACK_PROMPT
    assert pattern(a, tokens["p1"], code, rooms, chains).status_code == 200
    for round_number in range(1, 5):
        now = expire(rooms, code)
        state, _ = reconcile_room(code, rooms, chains, expired_only=True, now=now)
        same, repeated_events = reconcile_room(code, rooms, chains, expired_only=True, now=now)
        assert same.state_version == state.state_version and not repeated_events
        if round_number < 4:
            assert state.current_round == round_number + 1 and state.round_deadline > now
            next_assignment = json.loads(assignment(code, tokens["p1"], rooms, chains).get_body())["assignment"]
            assert next_assignment["kind"] == "pattern" and "prompt" not in next_assignment
    assert state.status == "listening"
    assert state.round_deadline > now
    assert reveal(code, tokens["p1"], rooms, chains).status_code == 409
    finish_by_deadlines(code, rooms, chains)
    final = json.loads(reveal(code, tokens["p1"], rooms, chains).get_body())
    assert len(final["chains"]) == 4
    for chain in final["chains"]:
        stages = chain["stages"]
        assert [stage["round"] for stage in stages] == [1, 2, 3, 4]
        assert len({stage["player_id"] for stage in stages}) == 4
        if chain["chain_id"] == "chain_2":
            assert not stages[0]["automatically_generated"]
            assert stages[0]["pattern"]["tempo"] == 145
        else:
            assert stages[0]["automatically_generated"]
            assert not any(stages[0]["pattern"]["tracks"][0]["steps"])
        assert all(stage["automatically_generated"] and stage["pattern"] == stages[0]["pattern"] for stage in stages[1:])
    assert reveal(code, "wrong-token", rooms, chains).status_code == 401


def test_parallel_reconciliation_uses_one_effective_version_and_transition():
    code, _, _, rooms, chains = start_room()
    now = expire(rooms, code)
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda _: reconcile_room(code, rooms, chains, expired_only=True, now=now), range(4)))
    assert sum(bool(events) for _, events in results) == 1
    assert len(chains.list_chains_for_session(code)) == 4
    now = expire(rooms, code)
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda _: reconcile_room(code, rooms, chains, expired_only=True, now=now), range(4)))
    assert sum(bool(events) for _, events in results) == 1
    assert rooms.get_room(code)["state"]["current_round"] == 2
    assert all(len(chain["versions"]) == 1 for chain in chains.list_chains_for_session(code))


def test_fallback_create_racing_a_genuine_prompt_preserves_genuine_winner(monkeypatch):
    code, _, tokens, rooms, chains = start_room()
    deadline = datetime.fromisoformat(rooms.get_room(code)["state"]["round_deadline"])
    waiting, release = Event(), Event()
    save = chains.save_chain

    def racing_save(doc):
        if doc["id"] == "chain_1" and doc.get("prompt_automatically_generated"):
            waiting.set()
            assert release.wait(5)
        return save(doc)

    monkeypatch.setattr(chains, "save_chain", racing_save)
    with ThreadPoolExecutor(max_workers=1) as pool:
        recovery = pool.submit(reconcile_room, code, rooms, chains, expired_only=True, now=deadline)
        try:
            assert waiting.wait(5)
            assert prompt(code, tokens["p1"], "Real prompt", rooms, chains).status_code == 200
        finally:
            release.set()
        assert recovery.result()[0].current_round == 1
    assert chains.get_chain(code, "chain_1")["original_prompt"] == "Real prompt"
    assert not chains.get_chain(code, "chain_1")["prompt_automatically_generated"]


def test_fallback_pattern_racing_genuine_submission_preserves_first_persisted_version(monkeypatch):
    code, _, tokens, rooms, chains = start_room()
    reconcile_room(code, rooms, chains, expired_only=True, now=expire(rooms, code))
    a = json.loads(assignment(code, tokens["p1"], rooms, chains).get_body())["assignment"]
    deadline = datetime.fromisoformat(rooms.get_room(code)["state"]["round_deadline"])
    waiting, release = Event(), Event()
    save = chains.save_chain

    def racing_save(doc):
        if doc["id"] == a["chain_id"] and doc["versions"][-1].get("automatically_generated"):
            waiting.set()
            assert release.wait(5)
        return save(doc)

    monkeypatch.setattr(chains, "save_chain", racing_save)
    with ThreadPoolExecutor(max_workers=1) as pool:
        recovery = pool.submit(reconcile_room, code, rooms, chains, expired_only=True, now=deadline)
        try:
            assert waiting.wait(5)
            assert pattern(a, tokens["p1"], code, rooms, chains).status_code == 200
        finally:
            release.set()
        assert recovery.result()[0].current_round == 2
    versions = chains.get_chain(code, a["chain_id"])["versions"]
    assert len(versions) == 1 and not versions[0]["automatically_generated"]
    assert versions[0]["pattern"]["tempo"] == 145


def test_interrupted_transition_is_reconciled_without_skipping_patterns():
    code, _, _, rooms, chains = start_room()
    reconcile_room(code, rooms, chains, expired_only=True, now=expire(rooms, code))
    doc = rooms.get_room(code)
    doc["state"]["status"] = "transitioning"
    doc["state"]["round_deadline"] = None
    doc["round_started_at"] = None
    rooms.save_room(doc)
    state, events = reconcile_room(code, rooms, chains, expired_only=True)
    assert state.current_round == 2 and state.status == "composing"
    assert len(events) == 1
    assert all(len(chain["versions"]) == 1 for chain in chains.list_chains_for_session(code))


def test_retries_recover_partial_chain_and_room_writes(monkeypatch):
    code, _, _, rooms, chains = start_room()
    now = expire(rooms, code)
    original = chains.save_chain

    def fail_second(doc):
        if doc["id"] == "chain_2":
            raise CosmosUnavailableError("temporary failure")
        original(doc)

    monkeypatch.setattr(chains, "save_chain", fail_second)
    with pytest.raises(CosmosUnavailableError):
        reconcile_room(code, rooms, chains, expired_only=True, now=now)
    assert len(chains.list_chains_for_session(code)) == 1
    monkeypatch.setattr(chains, "save_chain", original)
    save_room = rooms.save_room
    monkeypatch.setattr(rooms, "save_room", lambda _: (_ for _ in ()).throw(CosmosUnavailableError("temporary failure")))
    with pytest.raises(CosmosUnavailableError):
        reconcile_room(code, rooms, chains, expired_only=True, now=now)
    assert len(chains.list_chains_for_session(code)) == 4
    assert rooms.get_room(code)["state"]["status"] == "prompt_submission"
    monkeypatch.setattr(rooms, "save_room", save_room)
    assert reconcile_room(code, rooms, chains, expired_only=True, now=now)[0].current_round == 1

    now = expire(rooms, code)
    monkeypatch.setattr(rooms, "save_room", lambda _: (_ for _ in ()).throw(CosmosUnavailableError("temporary failure")))
    with pytest.raises(CosmosUnavailableError):
        reconcile_room(code, rooms, chains, expired_only=True, now=now)
    assert all(len(chain["versions"]) == 1 for chain in chains.list_chains_for_session(code))
    monkeypatch.setattr(rooms, "save_room", save_room)
    assert reconcile_room(code, rooms, chains, expired_only=True, now=now)[0].current_round == 2
    assert all(len(chain["versions"]) == 1 for chain in chains.list_chains_for_session(code))


def test_expiry_query_is_bounded_and_targets_only_active_room_documents():
    container = Mock()
    container.query_items.return_value = ["K7QX"]
    now = datetime.now(timezone.utc)
    assert CosmosRoomRepository(container).expired_room_codes(now) == ["K7QX"]
    kwargs = container.query_items.call_args.kwargs
    assert "TOP 24 VALUE c.roomId" in kwargs["query"]
    assert "c.type = 'room'" in kwargs["query"]
    assert "NOT IS_DEFINED(c.paused_at)" in kwargs["query"]
    assert "c.state.round_deadline <= @now" in kwargs["query"]
    assert "c.state.status = 'transitioning'" in kwargs["query"]
    assert kwargs["parameters"] == [{"name": "@now", "value": now.isoformat()}]
    assert kwargs["max_item_count"] == 24
