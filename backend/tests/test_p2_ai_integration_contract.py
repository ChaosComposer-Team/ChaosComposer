"""Black-box contractual tests for P2 AI secret challenge integration."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import azure.functions as func
import pytest
from pydantic import BaseModel

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import ai_service  # noqa: E402
import function_app  # noqa: E402
from ai_service import (  # noqa: E402
    AIConfigurationError,
    AIResponseError,
    AIUnavailableError,
)
from gameplay_service import (  # noqa: E402
    InMemoryRoomRepository,
    generate_ai_secret_challenges,
)
from pattern_store import InMemoryChainRepository  # noqa: E402


class _SpyAIService:
    """Fake/spy AIService recording generate_structured calls."""

    def __init__(
        self,
        *,
        prompts: list[str] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._prompts = prompts
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def generate_structured(
        self,
        prompt: str,
        schema: type[BaseModel],
        **kwargs: Any,
    ) -> BaseModel:
        self.calls.append({"prompt": prompt, "schema": schema, "kwargs": kwargs})
        if self._error is not None:
            raise self._error
        assert issubclass(schema, BaseModel)
        return schema(prompts=self._prompts if self._prompts is not None else [])


def _make_request(
    method: str,
    url: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    route_params: dict[str, str] | None = None,
) -> func.HttpRequest:
    raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    return func.HttpRequest(
        method=method,
        url=url,
        headers=req_headers,
        route_params=route_params or {},
        body=raw_body,
    )


def _parse_body(resp: func.HttpResponse) -> dict[str, Any]:
    return json.loads(resp.get_body().decode("utf-8"))


@pytest.fixture(autouse=True)
def _wire_in_memory_repositories(monkeypatch: pytest.MonkeyPatch) -> None:
    room_repo = InMemoryRoomRepository()
    chain_repo = InMemoryChainRepository()
    monkeypatch.setattr(function_app, "get_room_repository", lambda: room_repo)
    monkeypatch.setattr(function_app, "get_gameplay_room_repository", lambda: room_repo)
    monkeypatch.setattr(function_app, "get_chain_repository", lambda: chain_repo)


def _setup_ready_three_player_lobby() -> tuple[str, list[dict[str, str]], int]:
    """Create a 3-player room in lobby with all players ready.

    Returns (session_code, players, state_version) where players[0] is the host.
    """
    create_resp = function_app.create_session(
        _make_request(
            "POST",
            "http://localhost/api/sessions",
            body={"player_name": "Alice", "max_players": 6},
        )
    )
    assert create_resp.status_code == 201
    create_data = _parse_body(create_resp)
    session_code = create_data["session_code"]
    players = [
        {
            "player_id": create_data["player_id"],
            "player_token": create_data["player_token"],
        }
    ]

    for name in ("Bob", "Charlie"):
        join_resp = function_app.join_session(
            _make_request(
                "POST",
                f"http://localhost/api/sessions/{session_code}/players",
                route_params={"session_code": session_code},
                body={"player_name": name},
            )
        )
        assert join_resp.status_code == 201
        join_data = _parse_body(join_resp)
        players.append(
            {
                "player_id": join_data["player_id"],
                "player_token": join_data["player_token"],
            }
        )

    state_version = 0
    for player in players:
        ready_resp = function_app.set_ready(
            _make_request(
                "PUT",
                f"http://localhost/api/sessions/{session_code}/players/me/ready",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": session_code},
                body={"is_ready": True},
            )
        )
        assert ready_resp.status_code == 200
        state_version = _parse_body(ready_resp)["state_version"]

    return session_code, players, state_version


# ---------------------------------------------------------------------------
# 1. Unit contract: gameplay_service.generate_ai_secret_challenges
# ---------------------------------------------------------------------------


def test_generate_ai_secret_challenges_with_theme_passes_theme_and_count_and_strips() -> None:
    spy = _SpyAIService(
        prompts=[
            "  Neon sax solo in the rain  ",
            "\tCybernetic upright bassline\n",
            "   Hologram bebop breakbeat   ",
        ]
    )

    result = generate_ai_secret_challenges(3, "Cyberpunk Jazz", spy)

    assert len(spy.calls) == 1
    call = spy.calls[0]
    assert "Cyberpunk Jazz" in call["prompt"]
    assert "3" in call["prompt"]
    assert result == [
        "Neon sax solo in the rain",
        "Cybernetic upright bassline",
        "Hologram bebop breakbeat",
    ]
    assert len(set(result)) == 3


def test_generate_ai_secret_challenges_without_theme_works_for_random_generation() -> None:
    spy = _SpyAIService(
        prompts=[
            "  Haunted carnival waltz  ",
            "Underwater funk groove",
            "8-bit desert caravan",
        ]
    )

    result = generate_ai_secret_challenges(3, None, spy)

    assert len(spy.calls) == 1
    call = spy.calls[0]
    assert isinstance(call["prompt"], str)
    assert len(call["prompt"].strip()) > 0
    assert "3" in call["prompt"]
    assert result == [
        "Haunted carnival waltz",
        "Underwater funk groove",
        "8-bit desert caravan",
    ]


@pytest.mark.parametrize(
    "bad_prompts",
    [
        # Duplicate prompts (exact and after stripping)
        ["Neon sax", "Neon sax", "Bassline"],
        ["Neon sax", "  Neon sax  ", "Bassline"],
        # Empty / whitespace-only prompts
        ["Neon sax", "", "Bassline"],
        ["Neon sax", "   \t\n ", "Bassline"],
        # Wrong count (fewer and more than count=3)
        ["Neon sax", "Bassline"],
        ["Neon sax", "Bassline", "Bebop", "Synthwave"],
        # Prompt exceeding 500 characters
        ["Neon sax", "x" * 501, "Bassline"],
    ],
)
def test_generate_ai_secret_challenges_rejects_invalid_ai_prompts(
    bad_prompts: list[str],
) -> None:
    spy = _SpyAIService(prompts=bad_prompts)

    with pytest.raises(ValueError):
        generate_ai_secret_challenges(3, "Cyberpunk Jazz", spy)


# ---------------------------------------------------------------------------
# 2. End-to-end start_session with AI secret challenges
# ---------------------------------------------------------------------------


def test_start_session_ai_secret_generates_and_delivers_private_prompts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generated_prompts = [
        "Rain-slicked synth brass noir",
        "Android drummer polyrhythm",
        "Subway station saxophone echo",
    ]
    spy = _SpyAIService(prompts=generated_prompts)
    monkeypatch.setattr(ai_service, "get_ai_service", lambda: spy)

    session_code, players, state_version = _setup_ready_three_player_lobby()
    host_token = players[0]["player_token"]

    start_resp = function_app.start_session(
        _make_request(
            "POST",
            f"http://localhost/api/sessions/{session_code}/start",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": session_code},
            body={
                "expected_state_version": state_version,
                "game_mode": "ai_secret",
                "challenge_theme": "Cyberpunk Jazz",
            },
        )
    )

    assert start_resp.status_code == 200
    start_state = _parse_body(start_resp)
    assert start_state["status"] == "composing"
    assert start_state["current_round"] == 1
    assert start_state["total_rounds"] == 3
    assert start_state["game_mode"] == "ai_secret"
    assert start_state["challenge_theme"] == "Cyberpunk Jazz"

    assert len(spy.calls) == 1
    assert "Cyberpunk Jazz" in spy.calls[0]["prompt"]
    assert "3" in spy.calls[0]["prompt"]

    # SessionState must never leak any generated prompt
    serialized_start_state = json.dumps(start_state)
    for prompt in generated_prompts:
        assert prompt not in serialized_start_state

    get_state_resp = function_app.get_session(
        _make_request(
            "GET",
            f"http://localhost/api/sessions/{session_code}",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": session_code},
        )
    )
    assert get_state_resp.status_code == 200
    serialized_get_state = json.dumps(_parse_body(get_state_resp))
    for prompt in generated_prompts:
        assert prompt not in serialized_get_state

    # Each player privately receives a distinct generated prompt in get_assignment
    delivered_prompts: list[str] = []
    for player in players:
        assign_resp = function_app.get_assignment(
            _make_request(
                "GET",
                f"http://localhost/api/sessions/{session_code}/assignment",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": session_code},
            )
        )
        assert assign_resp.status_code == 200
        assignment = _parse_body(assign_resp)["assignment"]
        assert assignment["kind"] == "prompt"
        assert assignment["round"] == 1
        delivered_prompts.append(assignment["prompt"])

    assert len(delivered_prompts) == 3
    assert set(delivered_prompts) == set(generated_prompts)


# ---------------------------------------------------------------------------
# 3. Failure handling through start_session
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "spy_kwargs",
    [
        {"error": AIUnavailableError("Azure OpenAI unreachable")},
        {"error": AIResponseError("Malformed structured output")},
        {"prompts": ["Duplicate", "Duplicate", "Unique"]},
    ],
)
def test_start_session_returns_503_and_keeps_lobby_on_ai_failure(
    monkeypatch: pytest.MonkeyPatch,
    spy_kwargs: dict[str, Any],
) -> None:
    spy = _SpyAIService(**spy_kwargs)
    monkeypatch.setattr(ai_service, "get_ai_service", lambda: spy)

    session_code, players, state_version = _setup_ready_three_player_lobby()
    host_token = players[0]["player_token"]

    start_resp = function_app.start_session(
        _make_request(
            "POST",
            f"http://localhost/api/sessions/{session_code}/start",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": session_code},
            body={
                "expected_state_version": state_version,
                "game_mode": "ai_secret",
                "challenge_theme": "Cyberpunk Jazz",
            },
        )
    )

    assert start_resp.status_code == 503

    get_state_resp = function_app.get_session(
        _make_request(
            "GET",
            f"http://localhost/api/sessions/{session_code}",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": session_code},
        )
    )
    assert get_state_resp.status_code == 200
    state = _parse_body(get_state_resp)
    assert state["status"] == "lobby"
    assert state["current_round"] == 0


# ---------------------------------------------------------------------------
# 4. Fallback when AI service is unconfigured
# ---------------------------------------------------------------------------


def test_start_session_falls_back_to_default_generator_when_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _raise_unconfigured() -> Any:
        raise AIConfigurationError("Azure OpenAI environment variables not configured")

    monkeypatch.setattr(ai_service, "get_ai_service", _raise_unconfigured)

    session_code, players, state_version = _setup_ready_three_player_lobby()
    host_token = players[0]["player_token"]

    start_resp = function_app.start_session(
        _make_request(
            "POST",
            f"http://localhost/api/sessions/{session_code}/start",
            headers={"X-Player-Token": host_token},
            route_params={"session_code": session_code},
            body={
                "expected_state_version": state_version,
                "game_mode": "ai_secret",
                "challenge_theme": "Cyberpunk Jazz",
            },
        )
    )

    assert start_resp.status_code == 200
    start_state = _parse_body(start_resp)
    assert start_state["status"] == "composing"
    assert start_state["current_round"] == 1
    assert start_state["total_rounds"] == 3
    assert start_state["game_mode"] == "ai_secret"

    delivered_prompts: list[str] = []
    for player in players:
        assign_resp = function_app.get_assignment(
            _make_request(
                "GET",
                f"http://localhost/api/sessions/{session_code}/assignment",
                headers={"X-Player-Token": player["player_token"]},
                route_params={"session_code": session_code},
            )
        )
        assert assign_resp.status_code == 200
        assignment = _parse_body(assign_resp)["assignment"]
        assert assignment["kind"] == "prompt"
        prompt = assignment["prompt"]
        assert isinstance(prompt, str)
        assert len(prompt.strip()) > 0
        delivered_prompts.append(prompt)

    assert len(set(delivered_prompts)) == 3
