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
    execute_get_assignment,
    execute_reveal,
    execute_submit_pattern,
)
from pattern_store import InMemoryChainRepository, create_chain_document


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
                assert reasons == ["round_transitioning", "game_finished"]
                assert state["status"] == "finished"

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