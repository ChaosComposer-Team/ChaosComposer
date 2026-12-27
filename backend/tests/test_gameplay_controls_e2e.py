"""Black-box Pytest end-to-end tests for ChaosComposer gameplay controls & status.

Strictly derived from gameplay-controls-contract.md.
Run against a live server with:
    BASE_URL=http://localhost:7071/api pytest test_gameplay_controls_e2e.py
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
import requests

BASE_URL = os.environ.get("BASE_URL", "http://localhost:7071/api").rstrip("/")
TIMEOUT_SECONDS = float(os.environ.get("REQUEST_TIMEOUT", "15"))
TIMER_SECONDS = 240
TIMER_TOLERANCE_SECONDS = 15


@pytest.fixture(scope="module", autouse=True)
def _in_process_e2e_server():
    if os.environ.get("BASE_URL"):
        yield
        return

    import json
    import re
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import azure.functions as func
    import function_app
    from gameplay_service import InMemoryRoomRepository
    from pattern_store import InMemoryChainRepository
    from player_service import StoredRoom

    room_repo = InMemoryRoomRepository()
    chain_repo = InMemoryChainRepository()

    class _PlayerRepoAdapter:
        def create_if_absent(self, room: StoredRoom) -> None:
            room_repo.create_if_absent(room)

        def get_room(self, session_code: str) -> StoredRoom | None:
            doc = room_repo.get_room(session_code)
            if doc is None:
                return None
            return StoredRoom(
                state=doc.state,
                token_hashes=dict(doc.token_hashes),
                etag=doc.etag,
                raw_doc=dict(doc),
            )

        def save_if_unchanged(self, room: StoredRoom) -> None:
            room_repo.replace_room(room)

        def delete_if_unchanged(self, room: StoredRoom) -> None:
            with room_repo._lock:
                room_repo._store.pop(room.state.session_code, None)

    player_repo = _PlayerRepoAdapter()
    patcher = pytest.MonkeyPatch()
    patcher.setattr(function_app, "get_room_repository", lambda: player_repo)
    patcher.setattr(function_app, "get_gameplay_room_repository", lambda: room_repo)
    patcher.setattr(function_app, "get_chain_repository", lambda: chain_repo)
    patcher.setattr(function_app, "realtime_available", lambda: False)

    routes = [
        ("POST", re.compile(r"^/api/sessions$"), function_app.create_session),
        ("POST", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)/players$"), function_app.join_session),
        ("GET", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)$"), function_app.get_session),
        ("PUT", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)/players/me/ready$"), function_app.set_ready),
        ("DELETE", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)/players/me$"), function_app.leave_session),
        ("POST", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)/start$"), function_app.start_session),
        ("POST", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)/prompts$"), function_app.submit_prompt),
        ("GET", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)/assignment$"), function_app.get_assignment),
        ("POST", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)/submissions$"), function_app.submit_pattern),
        ("POST", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)/end$"), function_app.end_session_game),
        ("POST", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)/advance$"), function_app.advance_round),
        ("GET", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)/endgame$"), function_app.get_endgame),
        ("POST", re.compile(r"^/api/sessions/(?P<session_code>[^/]+)/endgame/(?P<action>[^/]+)$"), function_app.submit_endgame),
    ]

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _dispatch(self, method: str) -> None:
            path = self.path.split("?", 1)[0]
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length) if length else b""
            headers = {k: v for k, v in self.headers.items()}
            for route_method, pattern, handler in routes:
                if route_method != method:
                    continue
                match = pattern.match(path)
                if match:
                    req = func.HttpRequest(
                        method=method,
                        url=f"http://localhost{self.path}",
                        headers=headers,
                        route_params=match.groupdict(),
                        body=body,
                    )
                    try:
                        resp = handler(req)
                    except Exception as exc:
                        payload = json.dumps({"code": "internal", "detail": str(exc)}).encode()
                        self.send_response(500)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(payload)))
                        self.end_headers()
                        self.wfile.write(payload)
                        return
                    payload = resp.get_body() or b""
                    self.send_response(resp.status_code)
                    self.send_header("Content-Type", resp.mimetype or "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
            self.send_response(404)
            self.end_headers()

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PUT(self) -> None:
            self._dispatch("PUT")

        def do_DELETE(self) -> None:
            self._dispatch("DELETE")

    global BASE_URL
    previous_url = BASE_URL
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    BASE_URL = f"http://127.0.0.1:{port}/api"
    try:
        yield
    finally:
        BASE_URL = previous_url
        server.shutdown()
        server.server_close()
        patcher.undo()


# ---------------------------------------------------------------------------
# Helpers & Models
# ---------------------------------------------------------------------------


@dataclass
class Player:
    player_id: str
    player_token: str
    name: str
    is_host: bool = False


@dataclass
class Room:
    session_code: str
    players: list[Player] = field(default_factory=list)

    @property
    def host(self) -> Player:
        for player in self.players:
            if player.is_host:
                return player
        raise AssertionError("Room has no tracked host player")


def api_url(path: str) -> str:
    return f"{BASE_URL}/{path.lstrip('/')}"


def auth_headers(token: str) -> dict[str, str]:
    return {"X-Player-Token": token}


def sample_pattern(kick_every: int = 4) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "tempo": 120,
        "step_count": 16,
        "tracks": [
            {
                "instrument": "kick",
                "steps": [i % kick_every == 0 for i in range(16)],
            }
        ],
    }


def parse_deadline(value: str | None) -> datetime:
    assert value is not None, "Expected round_deadline to be set, got None"
    normalized = value.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def assert_deadline_approx_240s(
    state: dict[str, Any],
    before: datetime,
    after: datetime,
    tolerance_seconds: int = TIMER_TOLERANCE_SECONDS,
) -> None:
    deadline = parse_deadline(state.get("round_deadline"))
    earliest = before + timedelta(seconds=TIMER_SECONDS - tolerance_seconds)
    latest = after + timedelta(seconds=TIMER_SECONDS + tolerance_seconds)
    assert earliest <= deadline <= latest, (
        f"Expected round_deadline around now + {TIMER_SECONDS}s (±{tolerance_seconds}s); "
        f"got {deadline.isoformat()}, expected window [{earliest.isoformat()}, {latest.isoformat()}]"
    )


def create_ready_room(
    num_players: int = 3,
    max_players: int | None = None,
) -> Room:
    if max_players is None:
        max_players = max(3, num_players)
    names = [f"Player{i + 1}" for i in range(num_players)]

    resp = requests.post(
        api_url("/sessions"),
        json={"player_name": names[0], "max_players": max_players},
        timeout=TIMEOUT_SECONDS,
    )
    assert resp.status_code == 201, f"Create session failed: {resp.status_code} {resp.text}"
    data = resp.json()
    host = Player(
        player_id=data["player_id"],
        player_token=data["player_token"],
        name=names[0],
        is_host=True,
    )
    room = Room(session_code=data["session_code"], players=[host])

    for name in names[1:]:
        join_resp = requests.post(
            api_url(f"/sessions/{room.session_code}/players"),
            json={"player_name": name},
            timeout=TIMEOUT_SECONDS,
        )
        assert join_resp.status_code == 201, f"Join failed: {join_resp.status_code} {join_resp.text}"
        join_data = join_resp.json()
        room.players.append(
            Player(
                player_id=join_data["player_id"],
                player_token=join_data["player_token"],
                name=name,
                is_host=False,
            )
        )

    for player in room.players:
        ready_resp = requests.put(
            api_url(f"/sessions/{room.session_code}/players/me/ready"),
            headers=auth_headers(player.player_token),
            json={"is_ready": True},
            timeout=TIMEOUT_SECONDS,
        )
        assert ready_resp.status_code == 200, f"Ready failed: {ready_resp.status_code} {ready_resp.text}"

    return room


def get_state(room: Room, player: Player | None = None) -> dict[str, Any]:
    actor = player or room.host
    resp = requests.get(
        api_url(f"/sessions/{room.session_code}"),
        headers=auth_headers(actor.player_token),
        timeout=TIMEOUT_SECONDS,
    )
    assert resp.status_code == 200, f"GET session failed: {resp.status_code} {resp.text}"
    return resp.json()


def get_endgame(room: Room, player: Player | None = None) -> dict[str, Any]:
    actor = player or room.host
    resp = requests.get(
        api_url(f"/sessions/{room.session_code}/endgame"),
        headers=auth_headers(actor.player_token),
        timeout=TIMEOUT_SECONDS,
    )
    assert resp.status_code == 200, f"GET endgame failed: {resp.status_code} {resp.text}"
    return resp.json()


def start_game(
    room: Room,
    game_mode: str = "player_created",
    relay_circles: int = 1,
) -> dict[str, Any]:
    state = get_state(room)
    resp = requests.post(
        api_url(f"/sessions/{room.session_code}/start"),
        headers=auth_headers(room.host.player_token),
        json={
            "expected_state_version": state["state_version"],
            "relay_circles": relay_circles,
            "game_mode": game_mode,
        },
        timeout=TIMEOUT_SECONDS,
    )
    assert resp.status_code == 200, f"Start failed: {resp.status_code} {resp.text}"
    return resp.json()


def submit_prompt(room: Room, player: Player, prompt: str) -> dict[str, Any]:
    resp = requests.post(
        api_url(f"/sessions/{room.session_code}/prompts"),
        headers=auth_headers(player.player_token),
        json={"prompt": prompt},
        timeout=TIMEOUT_SECONDS,
    )
    assert resp.status_code == 200, f"Prompt submit failed: {resp.status_code} {resp.text}"
    return resp.json()


def get_assignment(room: Room, player: Player) -> dict[str, Any]:
    resp = requests.get(
        api_url(f"/sessions/{room.session_code}/assignment"),
        headers=auth_headers(player.player_token),
        timeout=TIMEOUT_SECONDS,
    )
    assert resp.status_code == 200, f"Get assignment failed: {resp.status_code} {resp.text}"
    return resp.json()["assignment"]


def submit_pattern(
    room: Room,
    player: Player,
    chain_id: str,
    expected_round: int,
    kick_every: int = 4,
) -> dict[str, Any]:
    resp = requests.post(
        api_url(f"/sessions/{room.session_code}/submissions"),
        headers=auth_headers(player.player_token),
        json={
            "chain_id": chain_id,
            "expected_round": expected_round,
            "submission_id": uuid.uuid4().hex,
            "pattern": sample_pattern(kick_every=kick_every),
        },
        timeout=TIMEOUT_SECONDS,
    )
    assert resp.status_code == 200, f"Pattern submit failed: {resp.status_code} {resp.text}"
    return resp.json()


def host_advance(
    room: Room,
    expected_state_version: int | None = None,
    expected_round: int | None = None,
    actor: Player | None = None,
) -> requests.Response:
    caller = actor or room.host
    if expected_state_version is None:
        expected_state_version = get_state(room, caller)["state_version"]
    body: dict[str, Any] = {"expected_state_version": expected_state_version}
    if expected_round is not None:
        body["expected_round"] = expected_round
    return requests.post(
        api_url(f"/sessions/{room.session_code}/advance"),
        headers=auth_headers(caller.player_token),
        json=body,
        timeout=TIMEOUT_SECONDS,
    )


def host_end(
    room: Room,
    body: dict[str, Any] | None = None,
    actor: Player | None = None,
) -> requests.Response:
    caller = actor or room.host
    payload = {} if body is None else body
    return requests.post(
        api_url(f"/sessions/{room.session_code}/end"),
        headers=auth_headers(caller.player_token),
        json=payload,
        timeout=TIMEOUT_SECONDS,
    )


def leave_game(room: Room, player: Player) -> requests.Response:
    return requests.delete(
        api_url(f"/sessions/{room.session_code}/players/me"),
        headers=auth_headers(player.player_token),
        timeout=TIMEOUT_SECONDS,
    )


def advance_until(
    room: Room,
    target_status: str,
    max_steps: int = 20,
) -> dict[str, Any]:
    state = get_state(room)
    for _ in range(max_steps):
        if state["status"] == target_status:
            return state
        resp = host_advance(room, expected_state_version=state["state_version"])
        assert resp.status_code == 200, (
            f"Advance from {state['status']} failed: {resp.status_code} {resp.text}"
        )
        state = resp.json()
    raise AssertionError(
        f"Did not reach status '{target_status}' within {max_steps} advances; last status='{state['status']}'"
    )


def setup_room_in_phase(
    phase: str,
    num_players: int = 3,
    relay_circles: int = 1,
) -> tuple[Room, dict[str, Any]]:
    room = create_ready_room(num_players=num_players)
    if phase == "lobby":
        return room, get_state(room)
    state = start_game(room, game_mode="player_created", relay_circles=relay_circles)
    if phase == "prompt_submission":
        return room, state
    state = advance_until(room, phase)
    return room, state


def endgame_action(
    room: Room,
    player: Player,
    action: str,
    body: dict[str, Any],
) -> requests.Response:
    return requests.post(
        api_url(f"/sessions/{room.session_code}/endgame/{action}"),
        headers=auth_headers(player.player_token),
        json=body,
        timeout=TIMEOUT_SECONDS,
    )


def assert_list_visible_to_all(
    room: Room,
    field_name: str,
    expected_ids: set[str],
    exact: bool = True,
) -> None:
    for viewer in room.players:
        viewer_state = get_state(room, viewer)
        actual_ids = set(viewer_state.get(field_name, []))
        if exact:
            assert actual_ids == expected_ids, (
                f"Viewer {viewer.name} saw {field_name}={actual_ids}, expected {expected_ids}"
            )
        else:
            assert expected_ids.issubset(actual_ids), (
                f"Viewer {viewer.name} saw {field_name}={actual_ids}, expected superset of {expected_ids}"
            )


# ---------------------------------------------------------------------------
# 1. Four-Minute (240s) Round Timers
# ---------------------------------------------------------------------------


class TestFourMinuteRoundTimers:
    def test_prompt_submission_timer_is_240s(self) -> None:
        room = create_ready_room(num_players=3)
        before = datetime.now(timezone.utc)
        state = start_game(room, game_mode="player_created", relay_circles=1)
        after = datetime.now(timezone.utc)

        assert state["status"] == "prompt_submission"
        assert_deadline_approx_240s(state, before, after)

    def test_composing_round_1_and_subsequent_timers_are_240s(self) -> None:
        room = create_ready_room(num_players=3)
        state = start_game(room, game_mode="player_created", relay_circles=1)
        assert state["status"] == "prompt_submission"

        before_r1 = datetime.now(timezone.utc)
        resp = host_advance(room, expected_state_version=state["state_version"])
        after_r1 = datetime.now(timezone.utc)
        assert resp.status_code == 200, resp.text
        state = resp.json()

        assert state["status"] == "composing"
        assert state["current_round"] == 1
        assert state["total_rounds"] >= 2
        assert_deadline_approx_240s(state, before_r1, after_r1)

        before_r2 = datetime.now(timezone.utc)
        resp = host_advance(room, expected_state_version=state["state_version"])
        after_r2 = datetime.now(timezone.utc)
        assert resp.status_code == 200, resp.text
        state = resp.json()

        assert state["status"] == "composing"
        assert state["current_round"] == 2
        assert_deadline_approx_240s(state, before_r2, after_r2)

    def test_guessing_timer_is_240s(self) -> None:
        room, listening_state = setup_room_in_phase("listening", num_players=3)

        before = datetime.now(timezone.utc)
        resp = host_advance(room, expected_state_version=listening_state["state_version"])
        after = datetime.now(timezone.utc)
        assert resp.status_code == 200, resp.text
        guessing_state = resp.json()

        assert guessing_state["status"] == "guessing"
        assert_deadline_approx_240s(guessing_state, before, after)

    def test_voting_timer_is_240s(self) -> None:
        room, prompt_reveal_state = setup_room_in_phase("prompt_reveal", num_players=3)

        before = datetime.now(timezone.utc)
        resp = host_advance(room, expected_state_version=prompt_reveal_state["state_version"])
        after = datetime.now(timezone.utc)
        assert resp.status_code == 200, resp.text
        voting_state = resp.json()

        assert voting_state["status"] == "voting"
        assert_deadline_approx_240s(voting_state, before, after)


# ---------------------------------------------------------------------------
# 2. Host End Game (POST /sessions/{session_code}/end)
# ---------------------------------------------------------------------------


class TestHostEndGame:
    def test_end_game_missing_and_invalid_token_401(self) -> None:
        room, _ = setup_room_in_phase("prompt_submission", num_players=3)

        missing = requests.post(
            api_url(f"/sessions/{room.session_code}/end"),
            json={},
            timeout=TIMEOUT_SECONDS,
        )
        assert missing.status_code == 401

        invalid = requests.post(
            api_url(f"/sessions/{room.session_code}/end"),
            headers=auth_headers("invalid-token-value"),
            json={},
            timeout=TIMEOUT_SECONDS,
        )
        assert invalid.status_code == 401

    def test_end_game_non_host_returns_403(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3)
        non_host = room.players[1]

        resp = host_end(
            room,
            body={"expected_state_version": state["state_version"]},
            actor=non_host,
        )
        assert resp.status_code == 403

    def test_end_game_stale_version_returns_409(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3)
        stale_version = max(0, state["state_version"] - 1) if state["state_version"] > 0 else 9999

        resp = host_end(room, body={"expected_state_version": stale_version})
        assert resp.status_code == 409

    def test_end_game_in_lobby_returns_409(self) -> None:
        room, state = setup_room_in_phase("lobby", num_players=3)

        resp = host_end(room, body={"expected_state_version": state["state_version"]})
        assert resp.status_code == 409

    def test_end_game_already_finished_returns_409(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3)
        first = host_end(room, body={"expected_state_version": state["state_version"]})
        assert first.status_code == 200
        finished = first.json()
        assert finished["status"] == "finished"

        second = host_end(room, body={"expected_state_version": finished["state_version"]})
        assert second.status_code == 409

    def test_end_game_unknown_room_returns_404(self) -> None:
        room = create_ready_room(num_players=3)
        resp = requests.post(
            api_url("/sessions/ZZZZZZ/end"),
            headers=auth_headers(room.host.player_token),
            json={},
            timeout=TIMEOUT_SECONDS,
        )
        assert resp.status_code == 404

    def test_end_game_with_empty_body_succeeds(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3)
        prev_version = state["state_version"]

        resp = host_end(room, body={})
        assert resp.status_code == 200, resp.text
        ended = resp.json()
        assert ended["status"] == "finished"
        assert ended["round_deadline"] is None
        assert ended["state_version"] > prev_version

        refetched = get_state(room)
        assert refetched["status"] == "finished"
        assert refetched["round_deadline"] is None

    @pytest.mark.parametrize(
        "phase",
        [
            "prompt_submission",
            "composing",
            "listening",
            "guessing",
            "guess_reveal",
            "prompt_reveal",
            "voting",
        ],
    )
    def test_end_game_from_active_phases(self, phase: str) -> None:
        room, state = setup_room_in_phase(phase, num_players=3)
        prev_version = state["state_version"]

        resp = host_end(room, body={"expected_state_version": prev_version})
        assert resp.status_code == 200, f"End from {phase} failed: {resp.status_code} {resp.text}"
        ended = resp.json()

        assert ended["status"] == "finished"
        assert ended["round_deadline"] is None
        assert ended["state_version"] > prev_version

        for viewer in room.players:
            viewed = get_state(room, viewer)
            assert viewed["status"] == "finished"
            assert viewed["round_deadline"] is None


# ---------------------------------------------------------------------------
# 3. Leave Game (DELETE /sessions/{session_code}/players/me)
# ---------------------------------------------------------------------------


class TestLeaveGame:
    def test_leave_game_missing_and_invalid_token_401(self) -> None:
        room = create_ready_room(num_players=3)

        missing = requests.delete(
            api_url(f"/sessions/{room.session_code}/players/me"),
            timeout=TIMEOUT_SECONDS,
        )
        assert missing.status_code == 401

        invalid = requests.delete(
            api_url(f"/sessions/{room.session_code}/players/me"),
            headers=auth_headers("invalid-token-value"),
            timeout=TIMEOUT_SECONDS,
        )
        assert invalid.status_code == 401

    def test_leave_game_unknown_room_returns_404(self) -> None:
        room = create_ready_room(num_players=3)
        resp = requests.delete(
            api_url("/sessions/ZZZZZZ/players/me"),
            headers=auth_headers(room.host.player_token),
            timeout=TIMEOUT_SECONDS,
        )
        assert resp.status_code == 404

    def test_leave_game_in_lobby_removes_player_and_revokes_token(self) -> None:
        room = create_ready_room(num_players=3)
        leaver = room.players[2]

        resp = leave_game(room, leaver)
        assert resp.status_code == 200, resp.text
        updated = resp.json()

        remaining_ids = {p["player_id"] for p in updated["players"]}
        assert leaver.player_id not in remaining_ids
        assert len(remaining_ids) == 2

        revoked_get = requests.get(
            api_url(f"/sessions/{room.session_code}"),
            headers=auth_headers(leaver.player_token),
            timeout=TIMEOUT_SECONDS,
        )
        assert revoked_get.status_code == 401

        revoked_leave = leave_game(room, leaver)
        assert revoked_leave.status_code == 401

    def test_leave_game_during_active_game_removes_player_and_revokes_token(self) -> None:
        room, _ = setup_room_in_phase("composing", num_players=3)
        leaver = room.players[1]

        resp = leave_game(room, leaver)
        assert resp.status_code == 200, resp.text
        updated = resp.json()

        remaining_ids = {p["player_id"] for p in updated["players"]}
        assert leaver.player_id not in remaining_ids
        assert len(remaining_ids) == 2

        revoked = requests.get(
            api_url(f"/sessions/{room.session_code}"),
            headers=auth_headers(leaver.player_token),
            timeout=TIMEOUT_SECONDS,
        )
        assert revoked.status_code in (401, 404)

    def test_leave_game_transfers_host_when_host_leaves_in_lobby(self) -> None:
        room = create_ready_room(num_players=3)
        old_host = room.host

        resp = leave_game(room, old_host)
        assert resp.status_code == 200, resp.text
        updated = resp.json()

        players = updated["players"]
        assert len(players) == 2
        assert old_host.player_id not in {p["player_id"] for p in players}
        hosts = [p for p in players if p["is_host"]]
        assert len(hosts) == 1, f"Expected exactly 1 new host, got {hosts}"

        revoked = requests.get(
            api_url(f"/sessions/{room.session_code}"),
            headers=auth_headers(old_host.player_token),
            timeout=TIMEOUT_SECONDS,
        )
        assert revoked.status_code in (401, 404)

    def test_leave_game_transfers_host_in_active_game_and_new_host_can_end(self) -> None:
        room, _ = setup_room_in_phase("prompt_submission", num_players=4)
        old_host = room.host

        resp = leave_game(room, old_host)
        assert resp.status_code == 200, resp.text
        updated = resp.json()
        assert updated["status"] == "prompt_submission"

        hosts = [p for p in updated["players"] if p["is_host"]]
        assert len(hosts) == 1
        new_host_id = hosts[0]["player_id"]
        new_host = next(p for p in room.players if p.player_id == new_host_id)

        end_resp = host_end(
            room,
            body={"expected_state_version": updated["state_version"]},
            actor=new_host,
        )
        assert end_resp.status_code == 200, end_resp.text
        assert end_resp.json()["status"] == "finished"

    def test_leave_below_three_players_abandons_active_game(self) -> None:
        room, _ = setup_room_in_phase("composing", num_players=3)
        leaver = room.players[1]
        remaining = room.players[0]

        resp = leave_game(room, leaver)
        assert resp.status_code == 200, resp.text
        updated = resp.json()
        assert updated["status"] == "finished"
        assert updated["ended_early"] is True
        assert updated["abandon_reason"] == "not_enough_players"

        endgame = get_endgame(room, remaining)
        assert endgame["stage"] == "finished"
        assert endgame["ended_early"] is True
        assert endgame["abandon_reason"] == "not_enough_players"

    def test_host_end_game_early_serves_endgame_snapshot(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3)
        resp = host_end(room, body={"expected_state_version": state["state_version"]})
        assert resp.status_code == 200, resp.text
        assert resp.json()["ended_early"] is True

        endgame = get_endgame(room, room.host)
        assert endgame["stage"] == "finished"
        assert endgame["ended_early"] is True
        assert endgame["chains"] == []

    def test_four_player_leaver_in_prompt_submission_compacts_without_collision(self) -> None:
        room, _ = setup_room_in_phase("prompt_submission", num_players=4)
        submit_prompt(room, room.players[0], "First prompt")
        submit_prompt(room, room.players[1], "Second prompt")

        leave_resp = leave_game(room, room.players[0])
        assert leave_resp.status_code == 200, leave_resp.text
        assert leave_resp.json()["status"] == "prompt_submission"

        submit_prompt(room, room.players[2], "Third prompt")
        state = submit_prompt(room, room.players[3], "Fourth prompt")
        assert state["status"] == "composing"
        assert state["current_round"] == 1
        assert state["total_rounds"] == 3

        remaining = room.players[1:]
        prompts = [get_assignment(room, p)["prompt"] for p in remaining]
        assert len(set(prompts)) == 3

    def test_four_player_leaver_in_composing_auto_fills_and_advances(self) -> None:
        room, _ = setup_room_in_phase("composing", num_players=4)
        leaver = room.players[1]
        remaining = [p for p in room.players if p.player_id != leaver.player_id]

        assert leave_game(room, leaver).status_code == 200
        for p in remaining:
            assignment = get_assignment(room, p)
            submit_pattern(room, p, assignment["chain_id"], 1)

        state = get_state(room, remaining[0])
        assert state["status"] == "composing"
        assert state["current_round"] == 2
        assert state["total_rounds"] == 4
        for p in remaining:
            next_assignment = get_assignment(room, p)
            assert next_assignment["round"] == 2
            assert "pattern" in next_assignment

    def test_four_player_leaver_in_endgame_voting_finishes_cleanly(self) -> None:
        room, _ = setup_room_in_phase("guessing", num_players=4)
        endgame = get_endgame(room)
        chain_id = endgame["chain"]["chain_id"]
        guess_players = [p for p in room.players if get_endgame(room, p).get("can_guess")]
        assert len(guess_players) >= 2
        leaver = guess_players[0]
        remaining = [p for p in room.players if p.player_id != leaver.player_id]

        for p in guess_players:
            r = endgame_action(room, p, "guess", {"chain_id": chain_id, "expected_stage": "guessing", "text": f"guess-{p.name}"})
            assert r.status_code == 200, r.text

        state = advance_until(room, "voting")
        assert state["status"] == "voting"

        for p in remaining:
            favs = get_endgame(room, p).get("favourite_targets") or []
            if leaver.player_id in favs:
                r = endgame_action(room, p, "favourite", {"chain_id": chain_id, "expected_stage": "voting", "target_player_id": leaver.player_id})
                assert r.status_code == 200, r.text
            elif favs:
                r = endgame_action(room, p, "favourite", {"chain_id": chain_id, "expected_stage": "voting", "target_player_id": favs[0]})
                assert r.status_code == 200, r.text

        assert leave_game(room, leaver).status_code == 200
        for p in remaining:
            r = endgame_action(room, p, "rating", {"chain_id": chain_id, "expected_stage": "voting", "rating": 4})
            assert r.status_code == 200, r.text

        after = get_state(room, remaining[0])
        assert after["status"] == "listening"
        new_host = next(p for p in remaining if any(pl["is_host"] and pl["player_id"] == p.player_id for pl in after["players"]))
        end_resp = host_end(room, body={"expected_state_version": after["state_version"]}, actor=new_host)
        assert end_resp.status_code == 200, end_resp.text
        final_endgame = get_endgame(room, remaining[0])
        assert final_endgame["stage"] == "finished"
        assert "results" in final_endgame

    def test_leave_game_last_player_leaves(self) -> None:
        room = create_ready_room(num_players=3)
        last_player = room.players[0]

        for player in room.players[1:]:
            r = leave_game(room, player)
            assert r.status_code == 200, r.text

        final_resp = leave_game(room, last_player)
        assert final_resp.status_code == 200, final_resp.text
        assert final_resp.json()["players"] == []

        revoked = requests.get(
            api_url(f"/sessions/{room.session_code}"),
            headers=auth_headers(last_player.player_token),
            timeout=TIMEOUT_SECONDS,
        )
        assert revoked.status_code in (401, 404)


# ---------------------------------------------------------------------------
# 4. Host Advance Game (POST /sessions/{session_code}/advance)
# ---------------------------------------------------------------------------


class TestHostAdvanceGame:
    def test_advance_missing_and_invalid_token_401(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3)

        missing = requests.post(
            api_url(f"/sessions/{room.session_code}/advance"),
            json={"expected_state_version": state["state_version"]},
            timeout=TIMEOUT_SECONDS,
        )
        assert missing.status_code == 401

        invalid = requests.post(
            api_url(f"/sessions/{room.session_code}/advance"),
            headers=auth_headers("invalid-token-value"),
            json={"expected_state_version": state["state_version"]},
            timeout=TIMEOUT_SECONDS,
        )
        assert invalid.status_code == 401

    def test_advance_non_host_returns_403(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3)
        non_host = room.players[1]

        resp = host_advance(
            room,
            expected_state_version=state["state_version"],
            actor=non_host,
        )
        assert resp.status_code == 403

    def test_advance_stale_version_returns_409(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3)
        stale_version = max(0, state["state_version"] - 1) if state["state_version"] > 0 else 9999

        resp = host_advance(room, expected_state_version=stale_version)
        assert resp.status_code == 409

    def test_advance_in_lobby_returns_409(self) -> None:
        room, state = setup_room_in_phase("lobby", num_players=3)

        resp = host_advance(room, expected_state_version=state["state_version"])
        assert resp.status_code == 409

    def test_advance_in_finished_returns_409(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3)
        ended = host_end(room, body={"expected_state_version": state["state_version"]})
        assert ended.status_code == 200

        resp = host_advance(room, expected_state_version=ended.json()["state_version"])
        assert resp.status_code == 409

    def test_advance_unknown_room_returns_404(self) -> None:
        room = create_ready_room(num_players=3)
        resp = requests.post(
            api_url("/sessions/ZZZZZZ/advance"),
            headers=auth_headers(room.host.player_token),
            json={"expected_state_version": 0},
            timeout=TIMEOUT_SECONDS,
        )
        assert resp.status_code == 404

    def test_advance_overrides_incomplete_prompt_and_composing_and_endgame_phases(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3, relay_circles=1)
        # Submit only 1 of 3 prompts to ensure advance overrides incomplete submissions.
        submit_prompt(room, room.players[0], "Partial prompt")
        state = get_state(room)
        assert state["status"] == "prompt_submission"

        # prompt_submission -> composing (round 1)
        prev_v = state["state_version"]
        resp = host_advance(room, expected_state_version=prev_v)
        assert resp.status_code == 200, resp.text
        state = resp.json()
        assert state["status"] == "composing"
        assert state["current_round"] == 1
        assert state["state_version"] > prev_v

        # Submit only 1 of 3 patterns in round 1.
        assignment = get_assignment(room, room.players[0])
        submit_pattern(room, room.players[0], assignment["chain_id"], expected_round=1)
        state = get_state(room)

        # composing rounds -> listening
        total_rounds = state["total_rounds"]
        while state["status"] == "composing":
            prev_v = state["state_version"]
            cur_round = state["current_round"]
            resp = host_advance(
                room,
                expected_state_version=prev_v,
                expected_round=cur_round,
            )
            assert resp.status_code == 200, resp.text
            state = resp.json()
            assert state["state_version"] > prev_v
            if cur_round < total_rounds:
                assert state["status"] == "composing"
                assert state["current_round"] == cur_round + 1
            else:
                assert state["status"] == "listening"

        # Walk through all chains: listening -> guessing -> guess_reveal -> prompt_reveal -> voting
        endgame = get_endgame(room)
        chain_count = endgame["chain_count"]
        assert chain_count >= 1

        expected_sequence = ["guessing", "guess_reveal", "prompt_reveal", "voting"]
        for chain_idx in range(chain_count):
            assert state["status"] == "listening"
            for expected_status in expected_sequence:
                prev_v = state["state_version"]
                resp = host_advance(room, expected_state_version=prev_v)
                assert resp.status_code == 200, resp.text
                state = resp.json()
                assert state["status"] == expected_status
                assert state["state_version"] > prev_v

            prev_v = state["state_version"]
            resp = host_advance(room, expected_state_version=prev_v)
            assert resp.status_code == 200, resp.text
            state = resp.json()
            assert state["state_version"] > prev_v
            if chain_idx < chain_count - 1:
                assert state["status"] == "listening"
            else:
                assert state["status"] == "finished"


# ---------------------------------------------------------------------------
# 5. Auto-Advance When All Actions Complete
# ---------------------------------------------------------------------------


class TestAutoAdvance:
    def test_auto_advance_prompt_submission_to_composing(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3, relay_circles=1)
        assert state["status"] == "prompt_submission"

        for idx, player in enumerate(room.players):
            state = submit_prompt(room, player, f"Funky bassline {idx}")
            if idx < len(room.players) - 1:
                assert state["status"] == "prompt_submission"

        assert state["status"] == "composing"
        assert state["current_round"] == 1

    def test_auto_advance_composing_rounds_to_listening(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3, relay_circles=1)
        for idx, player in enumerate(room.players):
            state = submit_prompt(room, player, f"Beat idea {idx}")
        assert state["status"] == "composing"

        total_rounds = state["total_rounds"]
        assert total_rounds >= 2

        for round_num in range(1, total_rounds + 1):
            assert state["status"] == "composing"
            assert state["current_round"] == round_num

            for idx, player in enumerate(room.players):
                assignment = get_assignment(room, player)
                state = submit_pattern(
                    room,
                    player,
                    chain_id=assignment["chain_id"],
                    expected_round=round_num,
                    kick_every=2 + (idx % 3),
                )
                if idx < len(room.players) - 1:
                    assert state["status"] == "composing"
                    assert state["current_round"] == round_num

            if round_num < total_rounds:
                assert state["status"] == "composing"
                assert state["current_round"] == round_num + 1
            else:
                assert state["status"] == "listening"

    def test_auto_advance_guessing_to_guess_reveal(self) -> None:
        room, _ = setup_room_in_phase("guessing", num_players=3, relay_circles=1)
        host_eg = get_endgame(room)
        chain_id = host_eg["chain"]["chain_id"]

        eligible_guessers = [
            p for p in room.players if get_endgame(room, p).get("can_guess")
        ]
        assert len(eligible_guessers) >= 1, "Expected at least one eligible guesser"

        state = get_state(room)
        for idx, player in enumerate(eligible_guessers):
            resp = endgame_action(
                room,
                player,
                "guess",
                {
                    "chain_id": chain_id,
                    "expected_stage": "guessing",
                    "text": f"My guess {idx}",
                },
            )
            assert resp.status_code == 200, resp.text
            state = resp.json()["room"]
            if idx < len(eligible_guessers) - 1:
                assert state["status"] == "guessing"

        assert state["status"] == "guess_reveal"

    def test_auto_advance_voting_multi_chain_to_finished(self) -> None:
        room, _ = setup_room_in_phase("voting", num_players=3, relay_circles=1)
        eg = get_endgame(room)
        chain_count = eg["chain_count"]
        assert chain_count >= 1

        for chain_idx in range(chain_count):
            state = get_state(room)
            assert state["status"] == "voting"
            chain_id = get_endgame(room)["chain"]["chain_id"]

            for idx, player in enumerate(room.players):
                player_eg = get_endgame(room, player)
                fav_targets = player_eg.get("favourite_targets") or []

                rating_resp = endgame_action(
                    room,
                    player,
                    "rating",
                    {
                        "chain_id": chain_id,
                        "expected_stage": "voting",
                        "rating": 4,
                    },
                )
                assert rating_resp.status_code == 200, rating_resp.text
                state = rating_resp.json()["room"]

                if fav_targets:
                    fav_resp = endgame_action(
                        room,
                        player,
                        "favourite",
                        {
                            "chain_id": chain_id,
                            "expected_stage": "voting",
                            "target_player_id": fav_targets[0],
                        },
                    )
                    assert fav_resp.status_code == 200, fav_resp.text
                    state = fav_resp.json()["room"]

                if idx < len(room.players) - 1:
                    assert state["status"] == "voting"

            if chain_idx < chain_count - 1:
                assert state["status"] == "listening"
                state = advance_until(room, "voting")
            else:
                assert state["status"] == "finished"


# ---------------------------------------------------------------------------
# 6. Player Completion Status Fields
# ---------------------------------------------------------------------------


class TestCompletionStatusFields:
    def test_prompted_player_ids_incremental_and_retained(self) -> None:
        room, state = setup_room_in_phase("prompt_submission", num_players=3)
        assert state.get("prompted_player_ids") == []

        submitted: set[str] = set()
        for idx, player in enumerate(room.players):
            state = submit_prompt(room, player, f"Theme {idx}")
            submitted.add(player.player_id)
            assert_list_visible_to_all(room, "prompted_player_ids", submitted, exact=True)

        assert state["status"] == "composing"
        # Retained after transitioning out of prompt_submission.
        assert_list_visible_to_all(room, "prompted_player_ids", submitted, exact=True)

    def test_submitted_player_ids_incremental_in_composing(self) -> None:
        room, state = setup_room_in_phase("composing", num_players=3)
        assert state.get("submitted_player_ids") == []

        submitted: set[str] = set()
        for idx, player in enumerate(room.players):
            assignment = get_assignment(room, player)
            state = submit_pattern(
                room,
                player,
                chain_id=assignment["chain_id"],
                expected_round=state["current_round"],
            )
            submitted.add(player.player_id)
            if idx < len(room.players) - 1:
                assert_list_visible_to_all(room, "submitted_player_ids", submitted, exact=True)

    def test_guessed_player_ids_incremental_in_guessing(self) -> None:
        room, state = setup_room_in_phase("guessing", num_players=3)
        assert state.get("guessed_player_ids") == []

        chain_id = get_endgame(room)["chain"]["chain_id"]
        eligible_guessers = [
            p for p in room.players if get_endgame(room, p).get("can_guess")
        ]
        assert len(eligible_guessers) >= 1

        guessed: set[str] = set()
        for idx, player in enumerate(eligible_guessers):
            resp = endgame_action(
                room,
                player,
                "guess",
                {
                    "chain_id": chain_id,
                    "expected_stage": "guessing",
                    "text": f"Guess {idx}",
                },
            )
            assert resp.status_code == 200, resp.text
            guessed.add(player.player_id)
            if idx < len(eligible_guessers) - 1:
                assert_list_visible_to_all(room, "guessed_player_ids", guessed, exact=True)

    def test_voted_player_ids_incremental_requires_rating_and_favourite(self) -> None:
        room, state = setup_room_in_phase("guessing", num_players=3)
        endgame = get_endgame(room)
        chain_id = endgame["chain"]["chain_id"]
        for player in room.players:
            if get_endgame(room, player).get("can_guess"):
                r = endgame_action(
                    room,
                    player,
                    "guess",
                    {"chain_id": chain_id, "expected_stage": "guessing", "text": f"guess-{player.name}"},
                )
                assert r.status_code == 200, r.text
        state = advance_until(room, "voting")
        assert state.get("voted_player_ids") == []

        chain_id = get_endgame(room)["chain"]["chain_id"]
        target_player = None
        target_favs: list[str] = []
        for player in room.players:
            favs = get_endgame(room, player).get("favourite_targets") or []
            if favs:
                target_player = player
                target_favs = favs
                break

        assert target_player is not None, "Expected at least one player with favourite_targets"

        # Rating alone should not mark an eligible-to-favourite player as voted.
        rating_resp = endgame_action(
            room,
            target_player,
            "rating",
            {
                "chain_id": chain_id,
                "expected_stage": "voting",
                "rating": 5,
            },
        )
        assert rating_resp.status_code == 200, rating_resp.text
        assert_list_visible_to_all(room, "voted_player_ids", set(), exact=True)

        # Submitting favourite completes required voting actions for this player.
        fav_resp = endgame_action(
            room,
            target_player,
            "favourite",
            {
                "chain_id": chain_id,
                "expected_stage": "voting",
                "target_player_id": target_favs[0],
            },
        )
        assert fav_resp.status_code == 200, fav_resp.text
        assert_list_visible_to_all(
            room,
            "voted_player_ids",
            {target_player.player_id},
            exact=True,
        )
