"""Full 4-player game cycle across assignment, submissions, SignalR, and reveal."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import sys
from pathlib import Path
import azure.functions as func

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gameplay_service import (
    InMemoryRoomRepository,
    StaleRoomError,
    execute_advance_round,
    execute_get_assignment,
    execute_reveal,
    execute_start_game,
    execute_submit_pattern,
    execute_submit_prompt,
)
from pattern_store import InMemoryChainRepository, create_chain_document, record_pattern_submission
from models import SubmitPatternRequest
from ending_helpers import finish_by_deadlines


class FakeSignalROut:
    def __init__(self) -> None:
        self.payloads: list[list[dict]] = []

    def set(self, val: str) -> None:
        self.payloads.append(json.loads(val))


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def setup_composing_room(deadline_offset_seconds: int = 60):
    room_repo = InMemoryRoomRepository()
    chain_repo = InMemoryChainRepository()
    session_code = "K7QX"
    player_tokens = {
        "p1": "tok_p1",
        "p2": "tok_p2",
        "p3": "tok_p3",
        "p4": "tok_p4",
    }
    players = [
        {"player_id": "p1", "name": "Earl", "is_host": True, "is_ready": True},
        {"player_id": "p2", "name": "Paul", "is_host": False, "is_ready": True},
        {"player_id": "p3", "name": "Adrian", "is_host": False, "is_ready": True},
        {"player_id": "p4", "name": "Tharun", "is_host": False, "is_ready": True},
    ]

    for idx, _ in enumerate(players, start=1):
        create_chain_document(chain_repo, session_code, f"chain_{idx}", f"Prompt {idx}")

    now = datetime.now(timezone.utc)
    deadline_iso = (now + timedelta(seconds=deadline_offset_seconds)).isoformat()
    room_doc = {
        "id": "room",
        "roomId": session_code,
        "type": "room",
        "state": {
            "session_code": session_code,
            "status": "composing",
            "state_version": 2,
            "current_round": 1,
            "total_rounds": 4,
            "players": players,
            "prompted_player_ids": ["p1", "p2", "p3", "p4"],
            "submitted_player_ids": [],
            "round_deadline": deadline_iso,
        },
        "token_hashes": {pid: _hash_token(tok) for pid, tok in player_tokens.items()},
        "round_index": 0,
        "player_order": ["p1", "p2", "p3", "p4"],
        "chain_ids": ["chain_1", "chain_2", "chain_3", "chain_4"],
        "initial_assignments": {
            "p1": "chain_2",
            "p2": "chain_3",
            "p3": "chain_4",
            "p4": "chain_1",
        },
        "prompt_chain_ids": {
            "p1": "chain_1",
            "p2": "chain_2",
            "p3": "chain_3",
            "p4": "chain_4",
        },
        "round_started_at": now.isoformat(),
    }
    room_repo.save_room(room_doc)
    return session_code, players, player_tokens, room_repo, chain_repo


def test_full_four_player_game_cycle_and_reveal():
    session_code, players, player_tokens, room_repo, chain_repo = setup_composing_room()

    early_reveal_req = func.HttpRequest(
        method="GET",
        url=f"/api/sessions/{session_code}/reveal",
        headers={"X-Player-Token": player_tokens["p1"]},
        body=b"",
    )
    assert execute_reveal(early_reveal_req, session_code, room_repo, chain_repo).status_code == 409

    saved_r1_request_body = None

    for round_num in range(1, 5):
        for idx, p in enumerate(players):
            token = player_tokens[p["player_id"]]

            assign_req = func.HttpRequest(
                method="GET",
                url=f"/api/sessions/{session_code}/assignment",
                headers={"X-Player-Token": token},
                body=b"",
            )
            assign_resp = execute_get_assignment(assign_req, session_code, room_repo, chain_repo)
            assert assign_resp.status_code == 200
            assignment = json.loads(assign_resp.get_body())["assignment"]

            if round_num == 1:
                assert assignment["kind"] == "prompt"
            else:
                assert assignment["kind"] == "pattern"
                assert "prompt" not in assignment

            body = {
                "chain_id": assignment["chain_id"],
                "expected_round": round_num,
                "submission_id": f"sub_r{round_num}_{p['player_id']}",
                "pattern": {
                    "schema_version": "1.0",
                    "tempo": 100.0 + (round_num * 10) + idx,
                    "step_count": 16,
                    "tracks": [{"instrument": "kick", "steps": [True] + [False] * 15}],
                },
            }
            if round_num == 1 and idx == 0:
                saved_r1_request_body = body

            signalr_out = FakeSignalROut()
            sub_req = func.HttpRequest(
                method="POST",
                url=f"/api/sessions/{session_code}/submissions",
                headers={"X-Player-Token": token},
                body=json.dumps(body).encode("utf-8"),
            )
            sub_resp = execute_submit_pattern(sub_req, session_code, signalr_out, room_repo, chain_repo)
            assert sub_resp.status_code == 200
            state = json.loads(sub_resp.get_body())
            assert "token_hashes" not in state

            assert len(signalr_out.payloads) == 1
            reasons = [msg["arguments"][0]["reason"] for msg in signalr_out.payloads[0]]
            if idx < 3:
                assert reasons == ["pattern_submitted"]
            elif round_num < 4:
                assert reasons == ["round_transitioning", "round_advanced"]
                assert state["current_round"] == round_num + 1
            else:
                assert reasons == ["round_transitioning", "listening_started"]
                assert state["status"] == "listening"

    retry_signalr = FakeSignalROut()
    retry_req = func.HttpRequest(
        method="POST",
        url=f"/api/sessions/{session_code}/submissions",
        headers={"X-Player-Token": player_tokens["p1"]},
        body=json.dumps(saved_r1_request_body).encode("utf-8"),
    )
    retry_resp = execute_submit_pattern(retry_req, session_code, retry_signalr, room_repo, chain_repo)
    assert retry_resp.status_code == 200
    assert retry_signalr.payloads == []

    reveal_req = func.HttpRequest(
        method="GET",
        url=f"/api/sessions/{session_code}/reveal",
        headers={"X-Player-Token": player_tokens["p1"]},
        body=b"",
    )
    assert execute_reveal(reveal_req, session_code, room_repo, chain_repo).status_code == 409
    visited = finish_by_deadlines(session_code, room_repo, chain_repo)
    assert visited == [(index, stage) for index in range(4) for stage in
                       ('listening', 'guessing', 'guess_reveal', 'prompt_reveal', 'voting')]
    reveal_resp = execute_reveal(reveal_req, session_code, room_repo, chain_repo)
    assert reveal_resp.status_code == 200
    reveal_data = json.loads(reveal_resp.get_body())
    assert len(reveal_data["chains"]) == 4
    for chain in reveal_data["chains"]:
        assert [s["round"] for s in chain["stages"]] == [1, 2, 3, 4]
        assert chain["final_version_id"] == f"{chain['chain_id']}_v4"


def test_invalid_or_missing_token_returns_401():
    session_code, _, _, room_repo, chain_repo = setup_composing_room()
    req = func.HttpRequest(
        method="GET",
        url=f"/api/sessions/{session_code}/assignment",
        headers={"X-Player-Token": "wrong_token"},
        body=b"",
    )
    assert execute_get_assignment(req, session_code, room_repo, chain_repo).status_code == 401


def test_wrong_chain_id_submission_returns_409():
    session_code, _, player_tokens, room_repo, chain_repo = setup_composing_room()
    body = {
        "chain_id": "chain_1",
        "expected_round": 1,
        "submission_id": "sub_wrong_chain",
        "pattern": {
            "schema_version": "1.0",
            "tempo": 120.0,
            "step_count": 16,
            "tracks": [{"instrument": "kick", "steps": [True] + [False] * 15}],
        },
    }
    req = func.HttpRequest(
        method="POST",
        url=f"/api/sessions/{session_code}/submissions",
        headers={"X-Player-Token": player_tokens["p1"]},
        body=json.dumps(body).encode("utf-8"),
    )
    assert execute_submit_pattern(req, session_code, FakeSignalROut(), room_repo, chain_repo).status_code == 409


def test_invalid_instrument_submission_returns_422():
    session_code, _, player_tokens, room_repo, chain_repo = setup_composing_room()
    body = {
        "chain_id": "chain_2",
        "expected_round": 1,
        "submission_id": "sub_bad_inst",
        "pattern": {
            "schema_version": "1.0",
            "tempo": 120.0,
            "step_count": 16,
            "tracks": [{"instrument": "kazoo", "steps": [True] + [False] * 15}],
        },
    }
    req = func.HttpRequest(
        method="POST",
        url=f"/api/sessions/{session_code}/submissions",
        headers={"X-Player-Token": player_tokens["p1"]},
        body=json.dumps(body).encode("utf-8"),
    )
    assert execute_submit_pattern(req, session_code, FakeSignalROut(), room_repo, chain_repo).status_code == 422


def test_expired_round_deadline_returns_409():
    session_code, _, player_tokens, room_repo, chain_repo = setup_composing_room(deadline_offset_seconds=-10)
    body = {
        "chain_id": "chain_2",
        "expected_round": 1,
        "submission_id": "sub_late",
        "pattern": {
            "schema_version": "1.0",
            "tempo": 120.0,
            "step_count": 16,
            "tracks": [{"instrument": "kick", "steps": [True] + [False] * 15}],
        },
    }
    req = func.HttpRequest(
        method="POST",
        url=f"/api/sessions/{session_code}/submissions",
        headers={"X-Player-Token": player_tokens["p1"]},
        body=json.dumps(body).encode("utf-8"),
    )
    assert execute_submit_pattern(req, session_code, FakeSignalROut(), room_repo, chain_repo).status_code == 409


def setup_lobby_room(player_count: int = 4, all_ready: bool = True):
    room_repo = InMemoryRoomRepository()
    chain_repo = InMemoryChainRepository()
    session_code = "K7QX"
    names = ["Earl", "Paul", "Adrian", "Tharun", "Alex", "Sam"]
    player_tokens = {f"p{i}": f"tok_p{i}" for i in range(1, player_count + 1)}
    players = [
        {
            "player_id": f"p{i}",
            "name": names[i - 1],
            "is_host": i == 1,
            "is_ready": all_ready or i == 1,
        }
        for i in range(1, player_count + 1)
    ]
    room_doc = {
        "id": "room",
        "roomId": session_code,
        "type": "room",
        "state": {
            "session_code": session_code,
            "status": "lobby",
            "state_version": 0,
            "max_players": 6,
            "current_round": 0,
            "total_rounds": 0,
            "players": players,
            "prompted_player_ids": [],
            "submitted_player_ids": [],
            "round_deadline": None,
        },
        "token_hashes": {pid: _hash_token(tok) for pid, tok in player_tokens.items()},
    }
    room_repo.save_room(room_doc)
    return session_code, players, player_tokens, room_repo, chain_repo


def _make_json_req(method: str, url: str, token: str, body: dict) -> func.HttpRequest:
    return func.HttpRequest(
        method=method,
        url=url,
        headers={"X-Player-Token": token},
        body=json.dumps(body).encode("utf-8"),
    )


def test_start_game_transitions_lobby_to_prompt_submission():
    session_code, _, player_tokens, room_repo, _ = setup_lobby_room(player_count=4, all_ready=True)
    signalr_out = FakeSignalROut()

    resp = execute_start_game(
        _make_json_req("POST", f"/api/sessions/{session_code}/start", player_tokens["p1"], {"expected_state_version": 0}),
        session_code,
        signalr_out,
        room_repo,
    )
    assert resp.status_code == 200
    state = json.loads(resp.get_body())
    assert state["status"] == "prompt_submission"
    assert state["current_round"] == 0
    assert state["total_rounds"] == 4
    assert state["state_version"] == 1
    assert len(signalr_out.payloads) == 1
    assert signalr_out.payloads[0][0]["arguments"][0]["reason"] == "prompt_submission_started"

    stored = room_repo.get_room(session_code)
    assert stored["player_order"] == ["p1", "p2", "p3", "p4"]


def test_start_game_rejects_non_host_403():
    session_code, _, player_tokens, room_repo, _ = setup_lobby_room()
    resp = execute_start_game(
        _make_json_req("POST", f"/api/sessions/{session_code}/start", player_tokens["p2"], {"expected_state_version": 0}),
        session_code,
        FakeSignalROut(),
        room_repo,
    )
    assert resp.status_code == 403


def test_start_game_rejects_unready_or_too_few_players_409():
    session_code, _, player_tokens, room_repo, _ = setup_lobby_room(player_count=4, all_ready=False)
    resp = execute_start_game(
        _make_json_req("POST", f"/api/sessions/{session_code}/start", player_tokens["p1"], {"expected_state_version": 0}),
        session_code,
        FakeSignalROut(),
        room_repo,
    )
    assert resp.status_code == 409

    code_small, _, tokens_small, repo_small, _ = setup_lobby_room(player_count=2, all_ready=True)
    resp_small = execute_start_game(
        _make_json_req("POST", f"/api/sessions/{code_small}/start", tokens_small["p1"], {"expected_state_version": 0}),
        code_small,
        FakeSignalROut(),
        repo_small,
    )
    assert resp_small.status_code == 409


def test_start_game_rejects_stale_state_version_409():
    session_code, _, player_tokens, room_repo, _ = setup_lobby_room()
    resp = execute_start_game(
        _make_json_req("POST", f"/api/sessions/{session_code}/start", player_tokens["p1"], {"expected_state_version": 99}),
        session_code,
        FakeSignalROut(),
        room_repo,
    )
    assert resp.status_code == 409


def test_submit_prompt_transitions_to_composing_and_rotates_assignments():
    session_code, players, player_tokens, room_repo, chain_repo = setup_lobby_room()
    assert execute_start_game(
        _make_json_req("POST", f"/api/sessions/{session_code}/start", player_tokens["p1"], {"expected_state_version": 0}),
        session_code,
        FakeSignalROut(),
        room_repo,
    ).status_code == 200

    for idx, p in enumerate(players):
        signalr_out = FakeSignalROut()
        resp = execute_submit_prompt(
            _make_json_req("POST", f"/api/sessions/{session_code}/prompts", player_tokens[p["player_id"]], {"prompt": f"Prompt {idx + 1}"}),
            session_code,
            signalr_out,
            room_repo,
            chain_repo,
        )
        assert resp.status_code == 200
        state = json.loads(resp.get_body())
        reason = signalr_out.payloads[0][0]["arguments"][0]["reason"]
        if idx < 3:
            assert state["status"] == "prompt_submission"
            assert reason == "prompt_submitted"
        else:
            assert state["status"] == "composing"
            assert state["current_round"] == 1
            assert reason == "composing_started"

    # Each player receives a different player's prompt in round 1
    for idx, p in enumerate(players):
        assign_req = func.HttpRequest(
            method="GET",
            url=f"/api/sessions/{session_code}/assignment",
            headers={"X-Player-Token": player_tokens[p["player_id"]]},
            body=b"",
        )
        assign_resp = execute_get_assignment(assign_req, session_code, room_repo, chain_repo)
        assert assign_resp.status_code == 200
        assignment = json.loads(assign_resp.get_body())["assignment"]
        assert assignment["kind"] == "prompt"
        assert assignment["prompt"] != f"Prompt {idx + 1}"


def test_submit_prompt_idempotent_retry_and_conflict():
    session_code, players, player_tokens, room_repo, chain_repo = setup_lobby_room()
    execute_start_game(
        _make_json_req("POST", f"/api/sessions/{session_code}/start", player_tokens["p1"], {"expected_state_version": 0}),
        session_code,
        FakeSignalROut(),
        room_repo,
    )
    for idx, p in enumerate(players):
        execute_submit_prompt(
            _make_json_req("POST", f"/api/sessions/{session_code}/prompts", player_tokens[p["player_id"]], {"prompt": f"Prompt {idx + 1}"}),
            session_code,
            FakeSignalROut(),
            room_repo,
            chain_repo,
        )

    retry_signalr = FakeSignalROut()
    retry_resp = execute_submit_prompt(
        _make_json_req("POST", f"/api/sessions/{session_code}/prompts", player_tokens["p1"], {"prompt": "Prompt 1"}),
        session_code,
        retry_signalr,
        room_repo,
        chain_repo,
    )
    assert retry_resp.status_code == 200
    assert retry_signalr.payloads == []

    conflict_resp = execute_submit_prompt(
        _make_json_req("POST", f"/api/sessions/{session_code}/prompts", player_tokens["p1"], {"prompt": "Changed prompt"}),
        session_code,
        FakeSignalROut(),
        room_repo,
        chain_repo,
    )
    assert conflict_resp.status_code == 409


def test_advance_round_validation_and_recovery():
    session_code, players, player_tokens, room_repo, chain_repo = setup_composing_room()

    # Non-host rejected
    assert execute_advance_round(
        _make_json_req("POST", f"/api/sessions/{session_code}/advance", player_tokens["p2"], {"expected_round": 1, "expected_state_version": 2}),
        session_code,
        FakeSignalROut(),
        room_repo,
        chain_repo,
    ).status_code == 403

    # Incomplete submissions overridden by host advance
    override_resp = execute_advance_round(
        _make_json_req("POST", f"/api/sessions/{session_code}/advance", player_tokens["p1"], {"expected_round": 1, "expected_state_version": 2}),
        session_code,
        FakeSignalROut(),
        room_repo,
        chain_repo,
    )
    assert override_resp.status_code == 200
    assert json.loads(override_resp.get_body())["current_round"] == 2

    # Fresh room for stale version and recovery advance
    session_code, players, player_tokens, room_repo, chain_repo = setup_composing_room()
    room_doc = room_repo.get_room(session_code)
    for player in players:
        pid = player["player_id"]
        record_pattern_submission(chain_repo, session_code, pid, player["name"], SubmitPatternRequest.model_validate({
            "chain_id": room_doc["initial_assignments"][pid], "expected_round": 1,
            "submission_id": f"recover_{pid}", "pattern": {"tempo": 120, "tracks": [{"instrument": "kick", "steps": [False] * 16}]},
        }))
    room_doc["state"]["submitted_player_ids"] = ["p1", "p2", "p3", "p4"]
    room_repo.save_room(room_doc)

    assert execute_advance_round(
        _make_json_req("POST", f"/api/sessions/{session_code}/advance", player_tokens["p1"], {"expected_round": 1, "expected_state_version": 99}),
        session_code,
        FakeSignalROut(),
        room_repo,
        chain_repo,
    ).status_code == 409

    signalr_out = FakeSignalROut()
    ok_resp = execute_advance_round(
        _make_json_req("POST", f"/api/sessions/{session_code}/advance", player_tokens["p1"], {"expected_round": 1, "expected_state_version": 2}),
        session_code,
        signalr_out,
        room_repo,
        chain_repo,
    )
    assert ok_resp.status_code == 200
    state = json.loads(ok_resp.get_body())
    assert state["status"] == "composing"
    assert state["current_round"] == 2
    assert state["submitted_player_ids"] == []
    assert [m["arguments"][0]["reason"] for m in signalr_out.payloads[0]] == ["round_transitioning", "round_advanced"]


def test_simultaneous_final_submissions_advance_round_once():
    session_code, players, player_tokens, room_repo, chain_repo = setup_composing_room()

    # First 3 players submit normally
    for p in players[:3]:
        assign = json.loads(
            execute_get_assignment(
                func.HttpRequest(method="GET", url=f"/api/sessions/{session_code}/assignment", headers={"X-Player-Token": player_tokens[p["player_id"]]}, body=b""),
                session_code,
                room_repo,
                chain_repo,
            ).get_body()
        )["assignment"]
        body = {
            "chain_id": assign["chain_id"],
            "expected_round": 1,
            "submission_id": f"sim_{p['player_id']}",
            "pattern": {"schema_version": "1.0", "tempo": 120.0, "step_count": 16, "tracks": [{"instrument": "kick", "steps": [True] + [False] * 15}]},
        }
        assert execute_submit_pattern(
            _make_json_req("POST", f"/api/sessions/{session_code}/submissions", player_tokens[p["player_id"]], body),
            session_code,
            FakeSignalROut(),
            room_repo,
            chain_repo,
        ).status_code == 200

    # Inject a single StaleRoomError on p4's first save attempt to simulate concurrent write
    original_save = room_repo.save_room
    calls = {"count": 0}

    def flaky_save(doc):
        calls["count"] += 1
        if calls["count"] == 1:
            raise StaleRoomError("Concurrent write")
        original_save(doc)

    room_repo.save_room = flaky_save  # type: ignore[method-assign]

    p4_assign = json.loads(
        execute_get_assignment(
            func.HttpRequest(method="GET", url=f"/api/sessions/{session_code}/assignment", headers={"X-Player-Token": player_tokens["p4"]}, body=b""),
            session_code,
            room_repo,
            chain_repo,
        ).get_body()
    )["assignment"]
    p4_body = {
        "chain_id": p4_assign["chain_id"],
        "expected_round": 1,
        "submission_id": "sim_p4",
        "pattern": {"schema_version": "1.0", "tempo": 120.0, "step_count": 16, "tracks": [{"instrument": "kick", "steps": [True] + [False] * 15}]},
    }
    signalr_out = FakeSignalROut()
    resp = execute_submit_pattern(
        _make_json_req("POST", f"/api/sessions/{session_code}/submissions", player_tokens["p4"], p4_body),
        session_code,
        signalr_out,
        room_repo,
        chain_repo,
    )
    assert resp.status_code == 200
    assert calls["count"] == 2
    state = json.loads(resp.get_body())
    assert state["current_round"] == 2
    assert state["submitted_player_ids"] == []
    assert [m["arguments"][0]["reason"] for m in signalr_out.payloads[0]] == ["round_transitioning", "round_advanced"]


def test_end_to_end_lobby_start_prompts_composing_and_reveal():
    session_code, players, player_tokens, room_repo, chain_repo = setup_lobby_room()

    assert execute_start_game(
        _make_json_req("POST", f"/api/sessions/{session_code}/start", player_tokens["p1"], {"expected_state_version": 0}),
        session_code,
        FakeSignalROut(),
        room_repo,
    ).status_code == 200

    for idx, p in enumerate(players):
        assert execute_submit_prompt(
            _make_json_req("POST", f"/api/sessions/{session_code}/prompts", player_tokens[p["player_id"]], {"prompt": f"Theme {idx + 1}"}),
            session_code,
            FakeSignalROut(),
            room_repo,
            chain_repo,
        ).status_code == 200

    for round_num in range(1, 5):
        for p in players:
            token = player_tokens[p["player_id"]]
            assign = json.loads(
                execute_get_assignment(
                    func.HttpRequest(method="GET", url=f"/api/sessions/{session_code}/assignment", headers={"X-Player-Token": token}, body=b""),
                    session_code,
                    room_repo,
                    chain_repo,
                ).get_body()
            )["assignment"]
            body = {
                "chain_id": assign["chain_id"],
                "expected_round": round_num,
                "submission_id": f"e2e_r{round_num}_{p['player_id']}",
                "pattern": {"schema_version": "1.0", "tempo": 110.0 + round_num, "step_count": 16, "tracks": [{"instrument": "kick", "steps": [True] + [False] * 15}]},
            }
            assert execute_submit_pattern(
                _make_json_req("POST", f"/api/sessions/{session_code}/submissions", token, body),
                session_code,
                FakeSignalROut(),
                room_repo,
                chain_repo,
            ).status_code == 200

    assert room_repo.get_room(session_code)['state']['status'] == 'listening'
    finish_by_deadlines(session_code, room_repo, chain_repo)
    reveal_resp = execute_reveal(
        func.HttpRequest(method="GET", url=f"/api/sessions/{session_code}/reveal", headers={"X-Player-Token": player_tokens["p1"]}, body=b""),
        session_code,
        room_repo,
        chain_repo,
    )
    assert reveal_resp.status_code == 200
    reveal = json.loads(reveal_resp.get_body())
    assert len(reveal["chains"]) == 4
    assert all(len(c["stages"]) == 4 for c in reveal["chains"])
