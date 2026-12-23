"""Black-box contract and end-to-end tests for P2 (AI-hosted secret challenge mode)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import azure.functions as func
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import function_app
from gameplay_service import InMemoryRoomRepository
from pattern_store import InMemoryChainRepository


def _req(
    method: str,
    url: str,
    *,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
    route_params: dict[str, str] | None = None,
) -> func.HttpRequest:
    return func.HttpRequest(
        method=method,
        url=url,
        headers=headers or {},
        route_params=route_params or {},
        body=json.dumps(body).encode("utf-8") if body is not None else b"",
    )


def _json(resp: func.HttpResponse) -> dict:
    return json.loads(resp.get_body().decode("utf-8"))


def _sample_pattern(tempo: int = 120) -> dict:
    return {
        "schema_version": "1.0",
        "tempo": tempo,
        "step_count": 16,
        "tracks": [
            {
                "instrument": "kick",
                "steps": [True] + [False] * 15,
            }
        ],
    }


@pytest.fixture(autouse=True)
def in_memory_repos(monkeypatch: pytest.MonkeyPatch) -> None:
    room_repo = InMemoryRoomRepository()
    chain_repo = InMemoryChainRepository()
    monkeypatch.setattr(function_app, "get_room_repository", lambda: room_repo)
    monkeypatch.setattr(function_app, "get_gameplay_room_repository", lambda: room_repo)
    monkeypatch.setattr(function_app, "get_chain_repository", lambda: chain_repo)


def _create_ready_room(num_players: int = 3) -> tuple[str, list[dict], dict]:
    create_resp = function_app.create_session(
        _req("POST", "/api/sessions", body={"player_name": "Host"})
    )
    assert create_resp.status_code == 201
    host = _json(create_resp)
    code = host["session_code"]
    players = [
        {
            "player_id": host["player_id"],
            "player_token": host["player_token"],
            "name": "Host",
        }
    ]

    for idx in range(2, num_players + 1):
        join_resp = function_app.join_session(
            _req(
                "POST",
                f"/api/sessions/{code}/players",
                route_params={"session_code": code},
                body={"player_name": f"Player{idx}"},
            )
        )
        assert join_resp.status_code == 201
        joined = _json(join_resp)
        players.append(
            {
                "player_id": joined["player_id"],
                "player_token": joined["player_token"],
                "name": f"Player{idx}",
            }
        )

    latest_state: dict = {}
    for player in players:
        ready_resp = function_app.set_ready(
            _req(
                "PUT",
                f"/api/sessions/{code}/players/me/ready",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": code},
                body={"is_ready": True},
            )
        )
        assert ready_resp.status_code == 200
        latest_state = _json(ready_resp)

    return code, players, latest_state


def test_default_game_mode_and_validation() -> None:
    code, players, lobby_state = _create_ready_room(3)
    host_token = players[0]["player_token"]

    assert lobby_state["game_mode"] == "player_created"
    assert lobby_state["challenge_theme"] is None

    # Invalid game_mode -> 422
    bad_mode = function_app.start_session(
        _req(
            "POST",
            f"/api/sessions/{code}/start",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": code},
            body={
                "expected_state_version": lobby_state["state_version"],
                "relay_circles": 1,
                "game_mode": "unknown_mode",
            },
        )
    )
    assert bad_mode.status_code == 422

    # challenge_theme > 100 chars -> 422
    long_theme = function_app.start_session(
        _req(
            "POST",
            f"/api/sessions/{code}/start",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": code},
            body={
                "expected_state_version": lobby_state["state_version"],
                "relay_circles": 1,
                "game_mode": "ai_secret",
                "challenge_theme": "x" * 101,
            },
        )
    )
    assert long_theme.status_code == 422

    # Default start -> player_created with challenge_theme None
    default_start = function_app.start_session(
        _req(
            "POST",
            f"/api/sessions/{code}/start",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": code},
            body={"expected_state_version": lobby_state["state_version"]},
        )
    )
    assert default_start.status_code == 200
    started = _json(default_start)
    assert started["game_mode"] == "player_created"
    assert started["challenge_theme"] is None
    assert started["status"] == "prompt_submission"


def test_ai_secret_start_with_theme_secrecy_and_assignments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code, players, lobby_state = _create_ready_room(3)
    host_token = players[0]["player_token"]

    spy_calls: list[tuple[int, str | None]] = []
    secret_prompts = [
        "Secret prompt alpha: bioluminescent bassline",
        "Secret prompt beta: abyssal arpeggio",
        "Secret prompt gamma: sunken sonar pulse",
    ]

    def spy_generator(count: int, theme: str | None) -> list[str]:
        spy_calls.append((count, theme))
        return secret_prompts[:count]

    monkeypatch.setattr(function_app, "get_secret_challenge_generator", lambda: spy_generator)

    start_resp = function_app.start_session(
        _req(
            "POST",
            f"/api/sessions/{code}/start",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": code},
            body={
                "expected_state_version": lobby_state["state_version"],
                "relay_circles": 1,
                "game_mode": "ai_secret",
                "challenge_theme": "Underwater Synth",
            },
        )
    )
    assert start_resp.status_code == 200
    started = _json(start_resp)

    assert spy_calls == [(3, "Underwater Synth")]
    assert started["status"] == "composing"
    assert started["current_round"] == 1
    assert started["total_rounds"] == 3
    assert started["game_mode"] == "ai_secret"
    assert started["challenge_theme"] == "Underwater Synth"
    assert started["round_deadline"] is not None

    # SessionState from start_session and get_session must never leak secret prompts
    started_raw = json.dumps(started)
    for prompt in secret_prompts:
        assert prompt not in started_raw

    for player in players:
        get_resp = function_app.get_session(
            _req(
                "GET",
                f"/api/sessions/{code}",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": code},
            )
        )
        assert get_resp.status_code == 200
        get_raw = get_resp.get_body().decode("utf-8")
        for prompt in secret_prompts:
            assert prompt not in get_raw

    # Calling submit_prompt in ai_secret mode is rejected with 409
    prompt_reject = function_app.submit_prompt(
        _req(
            "POST",
            f"/api/sessions/{code}/prompts",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": code},
            body={"prompt": "Manual prompt should fail"},
        )
    )
    assert prompt_reject.status_code == 409

    # Round 1: each player receives a distinct kind == "prompt" assignment
    seen_prompts: list[str] = []
    seen_chains: set[str] = set()
    for player in players:
        assign_resp = function_app.get_assignment(
            _req(
                "GET",
                f"/api/sessions/{code}/assignment",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": code},
            )
        )
        assert assign_resp.status_code == 200
        assignment = _json(assign_resp)["assignment"]
        assert assignment["kind"] == "prompt"
        assert assignment["round"] == 1
        assert assignment["prompt"] in secret_prompts
        seen_prompts.append(assignment["prompt"])
        seen_chains.add(assignment["chain_id"])

        submit_resp = function_app.submit_pattern(
            _req(
                "POST",
                f"/api/sessions/{code}/patterns",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": code},
                body={
                    "chain_id": assignment["chain_id"],
                    "expected_round": 1,
                    "submission_id": f"r1-{player['player_id']}",
                    "pattern": _sample_pattern(120),
                },
            )
        )
        assert submit_resp.status_code == 200

    assert len(set(seen_prompts)) == 3
    assert len(seen_chains) == 3

    # Round 2: get_assignment returns kind == "pattern" without "prompt"
    for player in players:
        assign_resp = function_app.get_assignment(
            _req(
                "GET",
                f"/api/sessions/{code}/assignment",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": code},
            )
        )
        assert assign_resp.status_code == 200
        assignment = _json(assign_resp)["assignment"]
        assert assignment["kind"] == "pattern"
        assert assignment["round"] == 2
        assert "prompt" not in assignment


def test_ai_secret_blank_theme_normalises_to_none_with_default_generator() -> None:
    code, players, lobby_state = _create_ready_room(3)
    host_token = players[0]["player_token"]

    start_resp = function_app.start_session(
        _req(
            "POST",
            f"/api/sessions/{code}/start",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": code},
            body={
                "expected_state_version": lobby_state["state_version"],
                "relay_circles": 1,
                "game_mode": "ai_secret",
                "challenge_theme": "   \t  ",
            },
        )
    )
    assert start_resp.status_code == 200
    started = _json(start_resp)
    assert started["status"] == "composing"
    assert started["game_mode"] == "ai_secret"
    assert started["challenge_theme"] is None

    prompts: list[str] = []
    for player in players:
        assign_resp = function_app.get_assignment(
            _req(
                "GET",
                f"/api/sessions/{code}/assignment",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": code},
            )
        )
        assert assign_resp.status_code == 200
        assignment = _json(assign_resp)["assignment"]
        assert assignment["kind"] == "prompt"
        assert isinstance(assignment["prompt"], str)
        assert assignment["prompt"].strip() != ""
        prompts.append(assignment["prompt"])

    assert len(set(prompts)) == 3


@pytest.mark.parametrize(
    "bad_generator",
    [
        lambda count, theme: (_ for _ in ()).throw(RuntimeError("Generator offline")),
        lambda count, theme: ["Duplicate prompt", "Duplicate prompt", "Unique prompt"][:count],
        lambda count, theme: ["Only one prompt"],
    ],
    ids=["raises_exception", "duplicate_prompts", "insufficient_prompts"],
)
def test_ai_secret_generator_failure_returns_503_and_stays_in_lobby(
    monkeypatch: pytest.MonkeyPatch,
    bad_generator,
) -> None:
    code, players, lobby_state = _create_ready_room(3)
    host_token = players[0]["player_token"]

    monkeypatch.setattr(function_app, "get_secret_challenge_generator", lambda: bad_generator)

    start_resp = function_app.start_session(
        _req(
            "POST",
            f"/api/sessions/{code}/start",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": code},
            body={
                "expected_state_version": lobby_state["state_version"],
                "relay_circles": 1,
                "game_mode": "ai_secret",
                "challenge_theme": "Space Opera",
            },
        )
    )
    assert start_resp.status_code == 503

    session_resp = function_app.get_session(
        _req(
            "GET",
            f"/api/sessions/{code}",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": code},
        )
    )
    assert session_resp.status_code == 200
    assert _json(session_resp)["status"] == "lobby"


def test_ai_secret_full_composing_lifecycle_and_secrecy_until_finished(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code, players, lobby_state = _create_ready_room(3)
    host_token = players[0]["player_token"]

    secret_prompts = [
        "Hidden challenge one",
        "Hidden challenge two",
        "Hidden challenge three",
    ]
    monkeypatch.setattr(
        function_app,
        "get_secret_challenge_generator",
        lambda: (lambda count, theme: secret_prompts[:count]),
    )

    start_resp = function_app.start_session(
        _req(
            "POST",
            f"/api/sessions/{code}/start",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": code},
            body={
                "expected_state_version": lobby_state["state_version"],
                "relay_circles": 1,
                "game_mode": "ai_secret",
            },
        )
    )
    assert start_resp.status_code == 200

    latest_state = _json(start_resp)
    for round_num in range(1, 4):
        assert latest_state["status"] == "composing"
        assert latest_state["current_round"] == round_num

        for player in players:
            assign_resp = function_app.get_assignment(
                _req(
                    "GET",
                    f"/api/sessions/{code}/assignment",
                    headers={"X-Player-Token": player["player_token"]},
                    route_params={"session_code": code},
                )
            )
            assert assign_resp.status_code == 200
            assignment = _json(assign_resp)["assignment"]
            assert assignment["round"] == round_num
            if round_num == 1:
                assert assignment["kind"] == "prompt"
            else:
                assert assignment["kind"] == "pattern"
                assert "prompt" not in assignment

            submit_resp = function_app.submit_pattern(
                _req(
                    "POST",
                    f"/api/sessions/{code}/patterns",
                    headers={"X-Player-Token": player["player_token"]},
                    route_params={"session_code": code},
                    body={
                        "chain_id": assignment["chain_id"],
                        "expected_round": round_num,
                        "submission_id": f"r{round_num}-{player['player_id']}",
                        "pattern": _sample_pattern(110 + round_num),
                    },
                )
            )
            assert submit_resp.status_code == 200
            latest_state = _json(submit_resp)
            raw_state = submit_resp.get_body().decode("utf-8")
            for prompt in secret_prompts:
                assert prompt not in raw_state

    assert latest_state["status"] == "listening"

    # Reveal must be rejected before status == "finished"
    reveal_early = function_app.get_reveal(
        _req(
            "GET",
            f"/api/sessions/{code}/reveal",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": code},
        )
    )
    assert reveal_early.status_code == 409

    # SessionState in listening must still not leak any secret prompt
    listening_resp = function_app.get_session(
        _req(
            "GET",
            f"/api/sessions/{code}",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": code},
        )
    )
    assert listening_resp.status_code == 200
    listening_raw = listening_resp.get_body().decode("utf-8")
    for prompt in secret_prompts:
        assert prompt not in listening_raw
