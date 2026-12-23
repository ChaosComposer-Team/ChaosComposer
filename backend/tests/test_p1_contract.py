from __future__ import annotations

from collections import Counter, defaultdict
import json
import sys
from pathlib import Path

import azure.functions as func
import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import function_app  # noqa: E402
from gameplay_service import InMemoryRoomRepository  # noqa: E402
from pattern_store import InMemoryChainRepository  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_repositories(monkeypatch: pytest.MonkeyPatch) -> None:
    room_repo = InMemoryRoomRepository()
    chain_repo = InMemoryChainRepository()
    monkeypatch.setattr(function_app, "get_room_repository", lambda: room_repo)
    monkeypatch.setattr(function_app, "get_gameplay_room_repository", lambda: room_repo)
    monkeypatch.setattr(function_app, "get_chain_repository", lambda: chain_repo)


def _make_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    route_params: dict[str, str] | None = None,
    body: dict | None = None,
) -> func.HttpRequest:
    raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
    return func.HttpRequest(
        method=method,
        url=url,
        headers=headers or {},
        route_params=route_params or {},
        body=raw_body,
    )


def _parse_json(response: func.HttpResponse) -> dict:
    return json.loads(response.get_body().decode("utf-8"))


def _create_session(player_name: str = "Host", max_players: int | None = None) -> func.HttpResponse:
    body: dict[str, object] = {"player_name": player_name}
    if max_players is not None:
        body["max_players"] = max_players
    return function_app.create_session(
        _make_request("POST", "http://localhost/api/sessions", body=body)
    )


def _join_session(session_code: str, player_name: str) -> func.HttpResponse:
    return function_app.join_session(
        _make_request(
            "POST",
            f"http://localhost/api/sessions/{session_code}/players",
            route_params={"session_code": session_code},
            body={"player_name": player_name},
        )
    )


def _set_ready(session_code: str, token: str, is_ready: bool = True) -> func.HttpResponse:
    return function_app.set_ready(
        _make_request(
            "PUT",
            f"http://localhost/api/sessions/{session_code}/players/me/ready",
            headers={"X-Player-Token": token},
            route_params={"session_code": session_code},
            body={"is_ready": is_ready},
        )
    )


def _get_session(session_code: str, token: str) -> func.HttpResponse:
    return function_app.get_session(
        _make_request(
            "GET",
            f"http://localhost/api/sessions/{session_code}",
            headers={"X-Player-Token": token},
            route_params={"session_code": session_code},
        )
    )


def _start_session(
    session_code: str,
    token: str,
    expected_state_version: int,
    relay_circles: int | None = None,
) -> func.HttpResponse:
    body: dict[str, object] = {"expected_state_version": expected_state_version}
    if relay_circles is not None:
        body["relay_circles"] = relay_circles
    return function_app.start_session(
        _make_request(
            "POST",
            f"http://localhost/api/sessions/{session_code}/start",
            headers={"X-Player-Token": token},
            route_params={"session_code": session_code},
            body=body,
        )
    )


def _submit_prompt(session_code: str, token: str, prompt: str) -> func.HttpResponse:
    return function_app.submit_prompt(
        _make_request(
            "POST",
            f"http://localhost/api/sessions/{session_code}/prompts",
            headers={"X-Player-Token": token},
            route_params={"session_code": session_code},
            body={"prompt": prompt},
        )
    )


def _get_assignment(session_code: str, token: str) -> func.HttpResponse:
    return function_app.get_assignment(
        _make_request(
            "GET",
            f"http://localhost/api/sessions/{session_code}/assignment",
            headers={"X-Player-Token": token},
            route_params={"session_code": session_code},
        )
    )


def _make_pattern(step_index: int = 0, tempo: int = 120) -> dict:
    steps = [False] * 16
    steps[step_index % 16] = True
    return {
        "schema_version": "1.0",
        "tempo": tempo,
        "step_count": 16,
        "tracks": [{"instrument": "kick", "steps": steps}],
    }


def _submit_pattern(
    session_code: str,
    token: str,
    *,
    chain_id: str,
    expected_round: int,
    submission_id: str,
    pattern: dict,
) -> func.HttpResponse:
    return function_app.submit_pattern(
        _make_request(
            "POST",
            f"http://localhost/api/sessions/{session_code}/patterns",
            headers={"X-Player-Token": token},
            route_params={"session_code": session_code},
            body={
                "chain_id": chain_id,
                "expected_round": expected_round,
                "submission_id": submission_id,
                "pattern": pattern,
            },
        )
    )


def _setup_ready_lobby(
    num_players: int,
    *,
    max_players: int = 6,
) -> tuple[str, list[dict[str, str]], dict]:
    assert num_players >= 1
    create_resp = _create_session("Player1", max_players=max_players)
    assert create_resp.status_code == 201
    host_data = _parse_json(create_resp)
    session_code = host_data["session_code"]
    players = [
        {
            "player_id": host_data["player_id"],
            "player_token": host_data["player_token"],
            "name": "Player1",
        }
    ]
    for idx in range(2, num_players + 1):
        join_resp = _join_session(session_code, f"Player{idx}")
        assert join_resp.status_code == 201
        joined = _parse_json(join_resp)
        players.append(
            {
                "player_id": joined["player_id"],
                "player_token": joined["player_token"],
                "name": f"Player{idx}",
            }
        )

    latest_state: dict = {}
    for player in players:
        ready_resp = _set_ready(session_code, player["player_token"], True)
        assert ready_resp.status_code == 200
        latest_state = _parse_json(ready_resp)

    return session_code, players, latest_state


def _run_full_game_and_verify_rotations(
    num_players: int,
    relay_circles: int | None,
) -> dict:
    expected_circles = 1 if relay_circles is None else relay_circles
    expected_total_rounds = num_players * expected_circles

    session_code, players, lobby_state = _setup_ready_lobby(num_players)
    assert lobby_state["status"] == "lobby"
    assert lobby_state["total_rounds"] == 0
    assert lobby_state["current_round"] == 0

    host_token = players[0]["player_token"]
    get_lobby_resp = _get_session(session_code, host_token)
    assert get_lobby_resp.status_code == 200
    get_lobby_state = _parse_json(get_lobby_resp)
    assert "relay_circles" in get_lobby_state

    start_resp = _start_session(
        session_code,
        host_token,
        lobby_state["state_version"],
        relay_circles=relay_circles,
    )
    assert start_resp.status_code == 200
    start_state = _parse_json(start_resp)
    assert start_state["status"] == "prompt_submission"
    assert start_state["relay_circles"] == expected_circles
    assert start_state["total_rounds"] == expected_total_rounds
    assert start_state["current_round"] == 0

    # Verify get_session also returns relay_circles
    get_started_resp = _get_session(session_code, host_token)
    assert get_started_resp.status_code == 200
    get_started_state = _parse_json(get_started_resp)
    assert get_started_state["relay_circles"] == expected_circles

    # Prompt submission phase
    latest_state: dict = start_state
    for idx, player in enumerate(players):
        prompt_resp = _submit_prompt(
            session_code, player["player_token"], f"Prompt from {idx + 1}"
        )
        assert prompt_resp.status_code == 200
        latest_state = _parse_json(prompt_resp)

    assert latest_state["status"] == "composing"
    assert latest_state["current_round"] == 1
    assert latest_state["total_rounds"] == expected_total_rounds
    assert latest_state["relay_circles"] == expected_circles

    # Track chain assignments per player and per circle
    player_chain_counts: dict[str, Counter[str]] = defaultdict(Counter)
    circle_player_chains: dict[tuple[int, str], list[str]] = defaultdict(list)

    for round_num in range(1, expected_total_rounds + 1):
        circle_idx = (round_num - 1) // num_players
        round_chains: list[str] = []

        for p_idx, player in enumerate(players):
            assign_resp = _get_assignment(session_code, player["player_token"])
            assert assign_resp.status_code == 200
            assignment = _parse_json(assign_resp)["assignment"]
            assert assignment["round"] == round_num
            chain_id = assignment["chain_id"]
            round_chains.append(chain_id)

            player_chain_counts[player["player_id"]][chain_id] += 1
            circle_player_chains[(circle_idx, player["player_id"])].append(chain_id)

            submit_resp = _submit_pattern(
                session_code,
                player["player_token"],
                chain_id=chain_id,
                expected_round=round_num,
                submission_id=f"sub-r{round_num}-p{p_idx}",
                pattern=_make_pattern(step_index=round_num + p_idx),
            )
            assert submit_resp.status_code == 200
            latest_state = _parse_json(submit_resp)

        # Every player gets a distinct chain in each round
        assert len(set(round_chains)) == num_players

        if round_num < expected_total_rounds:
            assert latest_state["status"] == "composing"
            assert latest_state["current_round"] == round_num + 1
        else:
            assert latest_state["status"] == "listening"

    # Verify each player contributed to every chain once per circle, and expected_circles times total
    all_chains = {
        chain_id
        for counts in player_chain_counts.values()
        for chain_id in counts.keys()
    }
    assert len(all_chains) == num_players
    for player in players:
        pid = player["player_id"]
        for chain_id in all_chains:
            assert player_chain_counts[pid][chain_id] == expected_circles
        for circle_idx in range(expected_circles):
            chains_in_circle = circle_player_chains[(circle_idx, pid)]
            assert len(chains_in_circle) == num_players
            assert set(chains_in_circle) == all_chains

    return latest_state


def test_create_room_max_players_boundaries() -> None:
    resp_3 = _create_session("Host3", max_players=3)
    assert resp_3.status_code == 201
    code_3 = _parse_json(resp_3)["session_code"]
    token_3 = _parse_json(resp_3)["player_token"]
    state_3 = _parse_json(_get_session(code_3, token_3))
    assert state_3["max_players"] == 3

    resp_6 = _create_session("Host6", max_players=6)
    assert resp_6.status_code == 201
    code_6 = _parse_json(resp_6)["session_code"]
    token_6 = _parse_json(resp_6)["player_token"]
    state_6 = _parse_json(_get_session(code_6, token_6))
    assert state_6["max_players"] == 6

    resp_2 = _create_session("Host2", max_players=2)
    assert resp_2.status_code == 422

    resp_7 = _create_session("Host7", max_players=7)
    assert resp_7.status_code == 422


def test_start_session_preconditions_players_ready_and_host() -> None:
    # Fewer than 3 players (2 ready players) -> 409
    code_2, players_2, state_2 = _setup_ready_lobby(2)
    resp_under = _start_session(code_2, players_2[0]["player_token"], state_2["state_version"])
    assert resp_under.status_code == 409

    # 3 players, not all ready -> 409
    create_resp = _create_session("Host")
    assert create_resp.status_code == 201
    host = _parse_json(create_resp)
    code = host["session_code"]
    p2 = _parse_json(_join_session(code, "P2"))
    p3 = _parse_json(_join_session(code, "P3"))
    _set_ready(code, host["player_token"], True)
    state_p2_ready = _parse_json(_set_ready(code, p2["player_token"], True))

    resp_unready = _start_session(
        code, host["player_token"], state_p2_ready["state_version"]
    )
    assert resp_unready.status_code == 409

    # Ready player 3, then non-host tries to start -> 403
    state_all_ready = _parse_json(_set_ready(code, p3["player_token"], True))
    resp_non_host = _start_session(
        code, p2["player_token"], state_all_ready["state_version"]
    )
    assert resp_non_host.status_code == 403


def test_three_player_default_relay_circles_end_to_end() -> None:
    final_state = _run_full_game_and_verify_rotations(num_players=3, relay_circles=None)
    assert final_state["status"] == "listening"
    assert final_state["relay_circles"] == 1
    assert final_state["total_rounds"] == 3


def test_three_players_three_circles_full_rotation() -> None:
    final_state = _run_full_game_and_verify_rotations(num_players=3, relay_circles=3)
    assert final_state["status"] == "listening"
    assert final_state["relay_circles"] == 3
    assert final_state["total_rounds"] == 9


def test_four_players_three_circles_full_rotation() -> None:
    final_state = _run_full_game_and_verify_rotations(num_players=4, relay_circles=3)
    assert final_state["status"] == "listening"
    assert final_state["relay_circles"] == 3
    assert final_state["total_rounds"] == 12


def test_five_players_relay_circles_rules() -> None:
    # 5 players with 2 circles -> total_rounds == 10 succeeds
    code_ok, players_ok, state_ok = _setup_ready_lobby(5)
    start_ok = _start_session(
        code_ok, players_ok[0]["player_token"], state_ok["state_version"], relay_circles=2
    )
    assert start_ok.status_code == 200
    started = _parse_json(start_ok)
    assert started["relay_circles"] == 2
    assert started["total_rounds"] == 10

    # 5 players with 3 circles -> rejected (409 or 422)
    code_bad, players_bad, state_bad = _setup_ready_lobby(5)
    start_bad = _start_session(
        code_bad, players_bad[0]["player_token"], state_bad["state_version"], relay_circles=3
    )
    assert start_bad.status_code in (409, 422)


def test_six_players_relay_circles_rules() -> None:
    # 6 players with 2 circles -> total_rounds == 12 succeeds
    code_ok, players_ok, state_ok = _setup_ready_lobby(6)
    start_ok = _start_session(
        code_ok, players_ok[0]["player_token"], state_ok["state_version"], relay_circles=2
    )
    assert start_ok.status_code == 200
    started = _parse_json(start_ok)
    assert started["relay_circles"] == 2
    assert started["total_rounds"] == 12

    # 6 players with 3 circles -> rejected (409 or 422)
    code_bad, players_bad, state_bad = _setup_ready_lobby(6)
    start_bad = _start_session(
        code_bad, players_bad[0]["player_token"], state_bad["state_version"], relay_circles=3
    )
    assert start_bad.status_code in (409, 422)


@pytest.mark.parametrize("invalid_circles", [0, 4])
def test_relay_circles_out_of_global_bounds_rejected(invalid_circles: int) -> None:
    code, players, state = _setup_ready_lobby(3)
    resp = _start_session(
        code,
        players[0]["player_token"],
        state["state_version"],
        relay_circles=invalid_circles,
    )
    assert resp.status_code in (409, 422)


def test_submit_pattern_validation_and_idempotency() -> None:
    code, players, lobby_state = _setup_ready_lobby(3)
    start_resp = _start_session(
        code, players[0]["player_token"], lobby_state["state_version"], relay_circles=1
    )
    assert start_resp.status_code == 200

    for idx, player in enumerate(players):
        assert _submit_prompt(code, player["player_token"], f"Prompt {idx}").status_code == 200

    p0_token = players[0]["player_token"]
    p0_assign = _parse_json(_get_assignment(code, p0_token))["assignment"]
    p1_assign = _parse_json(_get_assignment(code, players[1]["player_token"]))["assignment"]

    p0_chain = p0_assign["chain_id"]
    p1_chain = p1_assign["chain_id"]
    assert p0_chain != p1_chain

    pattern = _make_pattern(step_index=1, tempo=120)

    # Wrong chain_id -> 409
    wrong_chain_resp = _submit_pattern(
        code,
        p0_token,
        chain_id=p1_chain,
        expected_round=1,
        submission_id="sub-wrong-chain",
        pattern=pattern,
    )
    assert wrong_chain_resp.status_code == 409

    # Wrong expected_round -> 409
    wrong_round_resp = _submit_pattern(
        code,
        p0_token,
        chain_id=p0_chain,
        expected_round=2,
        submission_id="sub-wrong-round",
        pattern=pattern,
    )
    assert wrong_round_resp.status_code == 409

    # Valid submission -> 200
    ok_resp = _submit_pattern(
        code,
        p0_token,
        chain_id=p0_chain,
        expected_round=1,
        submission_id="sub-valid-1",
        pattern=pattern,
    )
    assert ok_resp.status_code == 200

    # Idempotent retry with identical submission_id + pattern -> 200
    retry_resp = _submit_pattern(
        code,
        p0_token,
        chain_id=p0_chain,
        expected_round=1,
        submission_id="sub-valid-1",
        pattern=pattern,
    )
    assert retry_resp.status_code == 200

    # Duplicate submission with same submission_id but conflicting pattern -> 409
    conflicting_pattern = _make_pattern(step_index=5, tempo=140)
    conflict_content_resp = _submit_pattern(
        code,
        p0_token,
        chain_id=p0_chain,
        expected_round=1,
        submission_id="sub-valid-1",
        pattern=conflicting_pattern,
    )
    assert conflict_content_resp.status_code == 409

    # Duplicate submission in same round with different submission_id -> 409
    conflict_id_resp = _submit_pattern(
        code,
        p0_token,
        chain_id=p0_chain,
        expected_round=1,
        submission_id="sub-different-id",
        pattern=pattern,
    )
    assert conflict_id_resp.status_code == 409
