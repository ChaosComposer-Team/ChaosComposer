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


@pytest.fixture
def repos(monkeypatch):
    room_repo = InMemoryRoomRepository()
    chain_repo = InMemoryChainRepository()
    monkeypatch.setattr(function_app, "get_room_repository", lambda: room_repo)
    monkeypatch.setattr(function_app, "get_gameplay_room_repository", lambda: room_repo)
    monkeypatch.setattr(function_app, "get_chain_repository", lambda: chain_repo)
    return room_repo, chain_repo


def _req(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    route_params: dict[str, str] | None = None,
    body: dict | None = None,
) -> func.HttpRequest:
    raw_body = b"" if body is None else json.dumps(body).encode("utf-8")
    return func.HttpRequest(
        method=method,
        url=url,
        headers=headers or {},
        route_params=route_params or {},
        body=raw_body,
    )


def _json(resp: func.HttpResponse) -> dict:
    return json.loads(resp.get_body().decode("utf-8"))


def _make_pattern(tempo: int = 120, active_step: int = 0) -> dict:
    steps = [i == active_step for i in range(16)]
    return {
        "schema_version": "1.0",
        "tempo": tempo,
        "step_count": 16,
        "tracks": [{"instrument": "kick", "steps": steps}],
    }


def _create_ready_3_player_room() -> tuple[str, dict[str, dict[str, str]], int]:
    create_resp = function_app.create_session(
        _req("POST", "/api/sessions", body={"player_name": "Alice", "max_players": 6})
    )
    assert create_resp.status_code == 201
    host_data = _json(create_resp)
    code = host_data["session_code"]

    p2_resp = function_app.join_session(
        _req(
            "POST",
            f"/api/sessions/{code}/players",
            route_params={"session_code": code},
            body={"player_name": "Bob"},
        )
    )
    assert p2_resp.status_code == 201
    p2_data = _json(p2_resp)

    p3_resp = function_app.join_session(
        _req(
            "POST",
            f"/api/sessions/{code}/players",
            route_params={"session_code": code},
            body={"player_name": "Carol"},
        )
    )
    assert p3_resp.status_code == 201
    p3_data = _json(p3_resp)

    players = {
        "host": {
            "player_id": host_data["player_id"],
            "player_token": host_data["player_token"],
            "name": "Alice",
        },
        "p2": {
            "player_id": p2_data["player_id"],
            "player_token": p2_data["player_token"],
            "name": "Bob",
        },
        "p3": {
            "player_id": p3_data["player_id"],
            "player_token": p3_data["player_token"],
            "name": "Carol",
        },
    }

    last_state = None
    for player in players.values():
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
        last_state = _json(ready_resp)

    assert last_state is not None
    return code, players, last_state["state_version"]


def _play_composing_rounds_to_listening(
    code: str,
    players: dict[str, dict[str, str]],
    total_rounds: int,
    *,
    tempo: int = 120,
    submission_prefix: str = "sub",
) -> tuple[dict, list[tuple[int, str, dict]]]:
    recorded_assignments: list[tuple[int, str, dict]] = []
    last_state: dict | None = None

    for round_num in range(1, total_rounds + 1):
        for idx, (key, player) in enumerate(players.items()):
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
            recorded_assignments.append((round_num, key, assignment))

            submit_resp = function_app.submit_pattern(
                _req(
                    "POST",
                    f"/api/sessions/{code}/patterns",
                    headers={"X-Player-Token": player["player_token"]},
                    route_params={"session_code": code},
                    body={
                        "chain_id": assignment["chain_id"],
                        "expected_round": round_num,
                        "submission_id": f"{submission_prefix}-r{round_num}-{key}",
                        "pattern": _make_pattern(tempo=tempo, active_step=(round_num + idx) % 16),
                    },
                )
            )
            assert submit_resp.status_code == 200
            last_state = _json(submit_resp)

    assert last_state is not None
    assert last_state["status"] == "listening"
    return last_state, recorded_assignments


def _play_player_created_to_listening(
    code: str,
    players: dict[str, dict[str, str]],
    state_version: int,
    prompts: dict[str, str],
    *,
    relay_circles: int = 1,
    tempo: int = 120,
    submission_prefix: str = "g1",
) -> tuple[dict, list[tuple[int, str, dict]]]:
    start_resp = function_app.start_session(
        _req(
            "POST",
            f"/api/sessions/{code}/start",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={
                "expected_state_version": state_version,
                "relay_circles": relay_circles,
                "game_mode": "player_created",
            },
        )
    )
    assert start_resp.status_code == 200
    assert _json(start_resp)["status"] == "prompt_submission"

    prompt_state = None
    for key, player in players.items():
        p_resp = function_app.submit_prompt(
            _req(
                "POST",
                f"/api/sessions/{code}/prompts",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": code},
                body={"prompt": prompts[key]},
            )
        )
        assert p_resp.status_code == 200
        prompt_state = _json(p_resp)

    assert prompt_state is not None
    assert prompt_state["status"] == "composing"
    assert prompt_state["current_round"] == 1
    total_rounds = prompt_state["total_rounds"]
    assert total_rounds == relay_circles * len(players)

    return _play_composing_rounds_to_listening(
        code,
        players,
        total_rounds,
        tempo=tempo,
        submission_prefix=submission_prefix,
    )


def _mark_room_finished(room_repo: InMemoryRoomRepository, session_code: str) -> None:
    def _set_finished(room: object) -> None:
        if isinstance(room, dict):
            if isinstance(room.get("state"), dict):
                room["state"]["status"] = "finished"
                room["phase"] = "FINISHED"
            else:
                room["status"] = "finished"
            return
        current = getattr(room, "status", None)
        if isinstance(current, str) and type(current) is str:
            room.status = "finished"
        elif current is not None:
            room.status = type(current)("finished")
        else:
            room.status = "finished"

    if hasattr(room_repo, "get_room"):
        room = room_repo.get_room(session_code)
        _set_finished(room)
        if hasattr(room_repo, "save_room"):
            room_repo.save_room(room)
        return
    if hasattr(room_repo, "get"):
        room = room_repo.get(session_code)
        _set_finished(room)
        if hasattr(room_repo, "save"):
            room_repo.save(room)
        return
    for attr in ("_rooms", "rooms"):
        store = getattr(room_repo, attr, None)
        if isinstance(store, dict) and session_code in store:
            _set_finished(store[session_code])
            return
    raise AssertionError("Unable to mark room finished in InMemoryRoomRepository")


def test_play_again_returns_404_for_missing_room(repos):
    resp = function_app.play_again(
        _req(
            "POST",
            "/api/sessions/ZZZZ/play-again",
            headers={"X-Player-Token": "any-token"},
            route_params={"session_code": "ZZZZ"},
            body={},
        )
    )
    assert resp.status_code == 404


def test_play_again_returns_401_for_missing_or_invalid_token(repos):
    room_repo, _ = repos
    code, players, sv = _create_ready_3_player_room()
    _play_player_created_to_listening(
        code,
        players,
        sv,
        {"host": "Prompt 1", "p2": "Prompt 2", "p3": "Prompt 3"},
    )
    _mark_room_finished(room_repo, code)

    missing_resp = function_app.play_again(
        _req(
            "POST",
            f"/api/sessions/{code}/play-again",
            route_params={"session_code": code},
            body={},
        )
    )
    assert missing_resp.status_code == 401

    invalid_resp = function_app.play_again(
        _req(
            "POST",
            f"/api/sessions/{code}/play-again",
            headers={"X-Player-Token": "not-a-valid-token"},
            route_params={"session_code": code},
            body={},
        )
    )
    assert invalid_resp.status_code == 401


def test_play_again_returns_403_for_non_host(repos):
    room_repo, _ = repos
    code, players, sv = _create_ready_3_player_room()
    _play_player_created_to_listening(
        code,
        players,
        sv,
        {"host": "Prompt 1", "p2": "Prompt 2", "p3": "Prompt 3"},
    )
    _mark_room_finished(room_repo, code)

    resp = function_app.play_again(
        _req(
            "POST",
            f"/api/sessions/{code}/play-again",
            headers={"X-Player-Token": players["p2"]["player_token"]},
            route_params={"session_code": code},
            body={},
        )
    )
    assert resp.status_code == 403

    get_resp = function_app.get_session(
        _req(
            "GET",
            f"/api/sessions/{code}",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
        )
    )
    assert get_resp.status_code == 200
    assert _json(get_resp)["status"] == "finished"


def test_play_again_returns_409_when_not_finished(repos):
    code, players, sv = _create_ready_3_player_room()

    # 1. lobby
    lobby_resp = function_app.play_again(
        _req(
            "POST",
            f"/api/sessions/{code}/play-again",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={},
        )
    )
    assert lobby_resp.status_code == 409

    # 2. prompt_submission
    start_resp = function_app.start_session(
        _req(
            "POST",
            f"/api/sessions/{code}/start",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={"expected_state_version": sv, "relay_circles": 1},
        )
    )
    assert start_resp.status_code == 200
    assert _json(start_resp)["status"] == "prompt_submission"

    prompt_sub_resp = function_app.play_again(
        _req(
            "POST",
            f"/api/sessions/{code}/play-again",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={},
        )
    )
    assert prompt_sub_resp.status_code == 409

    # 3. composing
    for key, prompt_text in [("host", "A"), ("p2", "B"), ("p3", "C")]:
        p_resp = function_app.submit_prompt(
            _req(
                "POST",
                f"/api/sessions/{code}/prompts",
                headers={"X-Player-Token": players[key]["player_token"]},
                route_params={"session_code": code},
                body={"prompt": prompt_text},
            )
        )
        assert p_resp.status_code == 200

    composing_resp = function_app.play_again(
        _req(
            "POST",
            f"/api/sessions/{code}/play-again",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={},
        )
    )
    assert composing_resp.status_code == 409

    # 4. listening
    _play_composing_rounds_to_listening(code, players, total_rounds=3)
    listening_resp = function_app.play_again(
        _req(
            "POST",
            f"/api/sessions/{code}/play-again",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={},
        )
    )
    assert listening_resp.status_code == 409


def test_play_again_returns_409_on_stale_expected_state_version(repos):
    room_repo, _ = repos
    code, players, sv = _create_ready_3_player_room()
    listening_state, _ = _play_player_created_to_listening(
        code,
        players,
        sv,
        {"host": "Prompt 1", "p2": "Prompt 2", "p3": "Prompt 3"},
    )
    _mark_room_finished(room_repo, code)

    stale_version = listening_state["state_version"] - 1
    resp = function_app.play_again(
        _req(
            "POST",
            f"/api/sessions/{code}/play-again",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={"expected_state_version": stale_version},
        )
    )
    assert resp.status_code == 409


def test_play_again_resets_state_and_retains_players(repos, monkeypatch):
    room_repo, _ = repos
    monkeypatch.setattr(
        function_app,
        "get_secret_challenge_generator",
        lambda: (lambda count, theme: [f"Secret {theme} {i}" for i in range(count)]),
    )

    code, players, sv = _create_ready_3_player_room()
    start_resp = function_app.start_session(
        _req(
            "POST",
            f"/api/sessions/{code}/start",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={
                "expected_state_version": sv,
                "relay_circles": 2,
                "game_mode": "ai_secret",
                "challenge_theme": "Space",
            },
        )
    )
    assert start_resp.status_code == 200
    listening_state, _ = _play_composing_rounds_to_listening(code, players, total_rounds=6)
    _mark_room_finished(room_repo, code)

    pre_version = listening_state["state_version"]
    resp = function_app.play_again(
        _req(
            "POST",
            f"/api/sessions/{code}/play-again",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={"expected_state_version": pre_version},
        )
    )
    assert resp.status_code == 200
    reset_state = _json(resp)

    assert reset_state["session_code"] == code
    assert reset_state["status"] == "lobby"
    assert reset_state["current_round"] == 0
    assert reset_state["total_rounds"] == 0
    assert reset_state["prompted_player_ids"] == []
    assert reset_state["submitted_player_ids"] == []
    assert reset_state["round_deadline"] is None
    assert reset_state["game_mode"] == "player_created"
    assert reset_state["challenge_theme"] is None
    assert reset_state["relay_circles"] == 1
    assert reset_state["state_version"] > pre_version

    expected_ids = {p["player_id"] for p in players.values()}
    returned_ids = {p["player_id"] for p in reset_state["players"]}
    assert returned_ids == expected_ids
    assert all(p["is_ready"] is False for p in reset_state["players"])

    host_players = [p for p in reset_state["players"] if p["is_host"]]
    assert len(host_players) == 1
    assert host_players[0]["player_id"] == players["host"]["player_id"]


def test_play_again_allows_second_full_player_created_game_without_leakage(repos):
    room_repo, _ = repos
    code, players, sv = _create_ready_3_player_room()

    game1_prompts = {
        "host": "Game1 Old Prompt Alpha",
        "p2": "Game1 Old Prompt Beta",
        "p3": "Game1 Old Prompt Gamma",
    }
    _play_player_created_to_listening(
        code,
        players,
        sv,
        game1_prompts,
        relay_circles=1,
        tempo=110,
        submission_prefix="g1",
    )
    _mark_room_finished(room_repo, code)

    pa_resp = function_app.play_again(
        _req(
            "POST",
            f"/api/sessions/{code}/play-again",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={},
        )
    )
    assert pa_resp.status_code == 200
    assert _json(pa_resp)["status"] == "lobby"

    # Re-ready all 3 players
    new_sv = None
    for player in players.values():
        r_resp = function_app.set_ready(
            _req(
                "PUT",
                f"/api/sessions/{code}/players/me/ready",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": code},
                body={"is_ready": True},
            )
        )
        assert r_resp.status_code == 200
        new_sv = _json(r_resp)["state_version"]

    assert new_sv is not None
    game2_prompts = {
        "host": "Game2 Fresh Prompt One",
        "p2": "Game2 Fresh Prompt Two",
        "p3": "Game2 Fresh Prompt Three",
    }
    g2_state, g2_assignments = _play_player_created_to_listening(
        code,
        players,
        new_sv,
        game2_prompts,
        relay_circles=1,
        tempo=145,
        submission_prefix="g2",
    )
    assert g2_state["status"] == "listening"

    round1_prompts = {
        a["prompt"] for rnd, _, a in g2_assignments if rnd == 1 and a["kind"] == "prompt"
    }
    assert round1_prompts == set(game2_prompts.values())
    assert round1_prompts.isdisjoint(set(game1_prompts.values()))

    round2plus_tempos = {
        a["pattern"]["tempo"]
        for rnd, _, a in g2_assignments
        if rnd >= 2 and a["kind"] == "pattern"
    }
    assert round2plus_tempos == {145}


def test_play_again_allows_second_full_ai_secret_game_without_leakage(repos, monkeypatch):
    room_repo, _ = repos
    code, players, sv = _create_ready_3_player_room()

    game1_prompts = {
        "host": "Game1 Secret Leak Check 1",
        "p2": "Game1 Secret Leak Check 2",
        "p3": "Game1 Secret Leak Check 3",
    }
    _play_player_created_to_listening(
        code,
        players,
        sv,
        game1_prompts,
        relay_circles=1,
        tempo=105,
        submission_prefix="g1",
    )
    _mark_room_finished(room_repo, code)

    pa_resp = function_app.play_again(
        _req(
            "POST",
            f"/api/sessions/{code}/play-again",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={},
        )
    )
    assert pa_resp.status_code == 200

    new_sv = None
    for player in players.values():
        r_resp = function_app.set_ready(
            _req(
                "PUT",
                f"/api/sessions/{code}/players/me/ready",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": code},
                body={"is_ready": True},
            )
        )
        assert r_resp.status_code == 200
        new_sv = _json(r_resp)["state_version"]

    assert new_sv is not None
    ai_prompts = [
        "AI2 Neon Cyber Beat",
        "AI2 Neon Synthwave Pulse",
        "AI2 Neon Midnight Bass",
    ]
    monkeypatch.setattr(
        function_app,
        "get_secret_challenge_generator",
        lambda: (lambda count, theme: list(ai_prompts[:count])),
    )

    start_resp = function_app.start_session(
        _req(
            "POST",
            f"/api/sessions/{code}/start",
            headers={"X-Player-Token": players["host"]["player_token"]},
            route_params={"session_code": code},
            body={
                "expected_state_version": new_sv,
                "relay_circles": 1,
                "game_mode": "ai_secret",
                "challenge_theme": "Neon",
            },
        )
    )
    assert start_resp.status_code == 200
    start_state = _json(start_resp)
    assert start_state["status"] == "composing"
    assert start_state["current_round"] == 1
    assert start_state["total_rounds"] == 3
    assert start_state["game_mode"] == "ai_secret"
    assert start_state["challenge_theme"] == "Neon"

    # SessionState must not leak any secret prompt
    start_blob = json.dumps(start_state)
    for secret in ai_prompts:
        assert secret not in start_blob

    g2_state, g2_assignments = _play_composing_rounds_to_listening(
        code,
        players,
        total_rounds=3,
        tempo=132,
        submission_prefix="g2-ai",
    )
    assert g2_state["status"] == "listening"

    round1_prompts = {
        a["prompt"] for rnd, _, a in g2_assignments if rnd == 1 and a["kind"] == "prompt"
    }
    assert round1_prompts == set(ai_prompts)
    assert round1_prompts.isdisjoint(set(game1_prompts.values()))
