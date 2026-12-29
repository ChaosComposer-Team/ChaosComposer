from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Lock
from player_service import set_player_ready
from player_service import leave_player
import json
import azure.functions as func

from player_http import (
    handle_join_http,
    handle_get_lobby_http,
    handle_ready_http,
    handle_leave_http,
    handle_settings_http,
)
import hashlib

import pytest

from models import GameStatus, PlayerInfo, SessionState
from player_service import (
    StoredRoom,
    VersionConflict,
    LobbyError,
    join_player,
    kick_player,
    set_prompt_matching,
)


class FakeRoomRepository:
    """Thread-safe fake supporting conditional room updates."""

    def __init__(self, state=None):
        self.lock = Lock()
        self.fail_next = False
        self.room = (
            StoredRoom(
                state=deepcopy(state),
                token_hashes={},
                etag="1",
            )
            if state is not None else None
        )

    def get_room(self, session_code):
        with self.lock:
            if self.room is None:
                return None
            if self.room.state.session_code != session_code:
                return None
            return deepcopy(self.room)

    def save_if_unchanged(self, room):
        with self.lock:
            if self.fail_next:
                self.fail_next = False
                raise VersionConflict()

            if self.room is None or self.room.etag != room.etag:
                raise VersionConflict()

            saved = deepcopy(room)
            saved.etag = str(int(self.room.etag) + 1)
            self.room = saved

    
    def delete_if_unchanged(self, room):
        with self.lock:
            if self.fail_next:
                self.fail_next = False
                raise VersionConflict()

            if self.room is None or self.room.etag != room.etag:
                raise VersionConflict()

            self.room = None



@pytest.fixture
def room():
    return SessionState(
        session_code="K7QX",
        status=GameStatus.lobby,
        state_version=0,
        current_round=0,
        total_rounds=0,
        players=[],
        prompted_player_ids=[],
        submitted_player_ids=[],
    )


def test_join_persists_player(room):
    repo = FakeRoomRepository(room)

    credentials = join_player(repo, "K7QX", "Ben")
    saved = repo.get_room("K7QX")

    assert len(saved.state.players) == 1
    assert saved.state.players[0].name == "Ben"
    assert saved.state.state_version == 1

    expected_hash = hashlib.sha256(
        credentials.player_token.encode()
    ).hexdigest()

    assert saved.token_hashes[credentials.player_id] == expected_hash

    # Public room state must not expose authentication secrets.
    assert "player_token" not in saved.state.model_dump_json()


def test_join_nonexistent_room():
    repo = FakeRoomRepository()

    with pytest.raises(LobbyError) as exc:
        join_player(repo, "MISSING", "Ben")

    assert exc.value.status_code == 404


def test_simultaneous_joins_last_slot(room):
    room.players = [
        PlayerInfo(
            player_id=f"p{i}",
            name=f"Player{i}",
            is_host=(i == 0),
            is_ready=False,
        )
        for i in range(5)
    ]

    repo = FakeRoomRepository(room)

    def attempt(name):
        try:
            join_player(repo, "K7QX", name)
            return 201
        except LobbyError as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ["Alice", "Bob"]))

    assert sorted(results) == [201, 409]
    assert len(repo.get_room("K7QX").state.players) == 6


def test_retries_after_version_conflict(room):
    repo = FakeRoomRepository(room)
    repo.fail_next = True

    join_player(repo, "K7QX", "Ben")

    saved = repo.get_room("K7QX")
    assert len(saved.state.players) == 1
    assert saved.state.players[0].name == "Ben"


def test_player_can_become_ready(room):
    repo = FakeRoomRepository(room)
    credentials = join_player(repo, "K7QX", "Ben")

    state = set_player_ready(
        repo, "K7QX", credentials.player_token, True
    )

    assert state.players[0].is_ready is True
    assert state.state_version == 2


def test_player_can_become_unready(room):
    repo = FakeRoomRepository(room)
    credentials = join_player(repo, "K7QX", "Ben")

    set_player_ready(
        repo, "K7QX", credentials.player_token, True
    )
    state = set_player_ready(
        repo, "K7QX", credentials.player_token, False
    )

    assert state.players[0].is_ready is False


def test_repeated_ready_request_is_idempotent(room):
    repo = FakeRoomRepository(room)
    credentials = join_player(repo, "K7QX", "Ben")

    first = set_player_ready(
        repo, "K7QX", credentials.player_token, True
    )
    original_version = first.state_version

    second = set_player_ready(
        repo, "K7QX", credentials.player_token, True
    )

    assert second.state_version == original_version


def test_invalid_token_cannot_change_readiness(room):
    repo = FakeRoomRepository(room)
    join_player(repo, "K7QX", "Ben")

    with pytest.raises(LobbyError) as exc:
        set_player_ready(repo, "K7QX", "fake-token", True)

    assert exc.value.status_code == 401
    assert repo.get_room("K7QX").state.players[0].is_ready is False


def test_readiness_rejected_after_game_starts(room):
    repo = FakeRoomRepository(room)
    credentials = join_player(repo, "K7QX", "Ben")

    repo.room.state.status = GameStatus.composing

    with pytest.raises(LobbyError) as exc:
        set_player_ready(
            repo, "K7QX", credentials.player_token, True
        )

    assert exc.value.status_code == 409


def test_ready_retries_after_version_conflict(room):
    repo = FakeRoomRepository(room)
    credentials = join_player(repo, "K7QX", "Ben")

    repo.fail_next = True

    state = set_player_ready(
        repo, "K7QX", credentials.player_token, True
    )

    assert state.players[0].is_ready is True
    assert repo.get_room("K7QX").state.players[0].is_ready is True


def test_only_host_can_kick_a_guest_before_start(room):
    repo = FakeRoomRepository(room)
    host = join_player(repo, "K7QX", "Ana")
    guest = join_player(repo, "K7QX", "Ben")
    repo.room.state.players[0].is_host = True

    for token, target in ((guest.player_token, host.player_id), (host.player_token, host.player_id)):
        with pytest.raises(LobbyError) as denied:
            kick_player(repo, "K7QX", token, target)
        assert denied.value.status_code == 403

    repo.room.state.status = GameStatus.composing
    with pytest.raises(LobbyError) as started:
        kick_player(repo, "K7QX", host.player_token, guest.player_id)
    assert started.value.status_code == 409

    repo.room.state.status = GameStatus.lobby
    state = kick_player(repo, "K7QX", host.player_token, guest.player_id)
    assert [player.player_id for player in state.players] == [host.player_id]
    with pytest.raises(LobbyError) as removed:
        leave_player(repo, "K7QX", guest.player_token)
    assert removed.value.status_code == 401


def test_only_the_host_changes_prompt_matching_and_only_in_the_lobby(room):
    repo = FakeRoomRepository(room)
    host = join_player(repo, "K7QX", "Ana")
    guest = join_player(repo, "K7QX", "Ben")
    repo.room.state.players[0].is_host = True
    before = repo.get_room("K7QX").state
    assert before.prompt_matching is True

    def put(token, body):
        response = handle_settings_http(func.HttpRequest("PUT", "/", headers={"X-Player-Token": token}, body=json.dumps(body).encode()), repo, "K7QX")
        return response.status_code, json.loads(response.get_body())

    assert put(guest.player_token, {"prompt_matching": False})[0] == 403
    assert put("wrong", {"prompt_matching": False})[0] == 401
    for body in ({}, {"prompt_matching": "false"}, {"prompt_matching": None}, {"prompt_matching": 0}, {"prompt_matching": False, "bars": 2}):
        assert put(host.player_token, body)[0] == 422
    assert repo.get_room("K7QX").state == before

    repo.fail_next = True  # Someone else changed the room at the same moment.
    status, state = put(host.player_token, {"prompt_matching": False})
    assert status == 200 and state["prompt_matching"] is False and state["state_version"] == before.state_version + 1
    assert [player["is_ready"] for player in state["players"]] == [player.is_ready for player in before.players]
    seen = handle_get_lobby_http(func.HttpRequest("GET", "/", headers={"X-Player-Token": guest.player_token}, body=b""), repo, "K7QX")
    assert json.loads(seen.get_body())["prompt_matching"] is False
    assert put(host.player_token, {"prompt_matching": False})[1]["state_version"] == state["state_version"]  # A repeat changes nothing.

    repo.room.state.status = GameStatus.composing
    assert put(host.player_token, {"prompt_matching": True})[0] == 409
    assert repo.get_room("K7QX").state.prompt_matching is False


def test_non_host_can_leave(room):
    repo = FakeRoomRepository(room)

    host = join_player(repo, "K7QX", "Ana")
    guest = join_player(repo, "K7QX", "Ben")

    repo.room.state.players[0].is_host = True

    state = leave_player(
        repo, "K7QX", guest.player_token
    )

    assert len(state.players) == 1
    assert state.players[0].player_id == host.player_id
    assert state.players[0].is_host is True


def test_host_leaving_transfers_ownership(room):
    repo = FakeRoomRepository(room)

    host = join_player(repo, "K7QX", "Ana")
    second = join_player(repo, "K7QX", "Ben")
    join_player(repo, "K7QX", "Charlie")

    repo.room.state.players[0].is_host = True

    state = leave_player(
        repo, "K7QX", host.player_token
    )

    assert len(state.players) == 2
    assert state.players[0].player_id == second.player_id
    assert state.players[0].is_host is True
    assert state.players[1].is_host is False


def test_last_player_leaving_deletes_room(room):
    repo = FakeRoomRepository(room)

    player = join_player(repo, "K7QX", "Ana")

    state = leave_player(
        repo, "K7QX", player.player_token
    )

    assert state.players == []
    assert repo.get_room("K7QX") is None


def test_invalid_token_cannot_remove_player(room):
    repo = FakeRoomRepository(room)
    join_player(repo, "K7QX", "Ana")

    with pytest.raises(LobbyError) as exc:
        leave_player(repo, "K7QX", "invalid-token")

    assert exc.value.status_code == 401
    assert len(repo.get_room("K7QX").state.players) == 1


def test_can_leave_during_active_game(room):
    repo = FakeRoomRepository(room)
    player = join_player(repo, "K7QX", "Ana")

    repo.room.state.status = GameStatus.composing

    state = leave_player(repo, "K7QX", player.player_token)
    assert all(p.player_id != player.player_id for p in state.players)


def test_cannot_leave_after_game_finishes(room):
    repo = FakeRoomRepository(room)
    player = join_player(repo, "K7QX", "Ana")

    repo.room.state.status = GameStatus.finished

    with pytest.raises(LobbyError) as exc:
        leave_player(repo, "K7QX", player.player_token)

    assert exc.value.status_code == 409


def test_leave_retries_after_conflict(room):
    repo = FakeRoomRepository(room)

    join_player(repo, "K7QX", "Ana")
    guest = join_player(repo, "K7QX", "Ben")

    repo.fail_next = True

    state = leave_player(
        repo, "K7QX", guest.player_token
    )

    assert len(state.players) == 1
    assert state.players[0].name == "Ana"


def make_request(method, data=None, token=None):
    headers = {"Content-Type": "application/json"}

    if token is not None:
        headers["X-Player-Token"] = token

    return func.HttpRequest(
        method=method,
        url="http://localhost:7071/api/sessions/K7QX",
        headers=headers,
        route_params={"session_code": "K7QX"},
        body=json.dumps(data).encode() if data is not None else b"",
    )


def test_http_join_creates_player(room):
    repo = FakeRoomRepository(room)

    request = make_request(
        "POST", {"player_name": "Ben"}
    )
    response = handle_join_http(request, repo, "K7QX")

    assert response.status_code == 201

    result = json.loads(response.get_body())
    assert result["player_id"]
    assert result["player_token"]
    assert len(repo.get_room("K7QX").state.players) == 1


def test_http_get_lobby_requires_authentication(room):
    repo = FakeRoomRepository(room)
    join_player(repo, "K7QX", "Ben")

    response = handle_get_lobby_http(
        make_request("GET"), repo, "K7QX"
    )

    assert response.status_code == 401


def test_http_get_lobby_never_exposes_tokens(room):
    repo = FakeRoomRepository(room)
    credentials = join_player(repo, "K7QX", "Ben")

    response = handle_get_lobby_http(
        make_request("GET", token=credentials.player_token),
        repo,
        "K7QX",
    )

    assert response.status_code == 200
    body = json.loads(response.get_body())
    assert len(body["players"]) == 1
    assert credentials.player_token not in response.get_body().decode()


def test_http_ready_and_leave(room):
    repo = FakeRoomRepository(room)
    credentials = join_player(repo, "K7QX", "Ben")

    ready = handle_ready_http(
        make_request(
            "PUT",
            {"is_ready": True},
            credentials.player_token,
        ),
        repo,
        "K7QX",
    )

    assert ready.status_code == 200
    assert json.loads(ready.get_body())["players"][0]["is_ready"]

    leave = handle_leave_http(
        make_request(
            "DELETE", token=credentials.player_token
        ),
        repo,
        "K7QX",
    )

    assert leave.status_code == 200
    assert repo.get_room("K7QX") is None


def test_http_rejects_invalid_join_body(room):
    repo = FakeRoomRepository(room)

    response = handle_join_http(
        make_request("POST", {"player_name": ""}),
        repo,
        "K7QX",
    )

    assert response.status_code == 422
    assert repo.get_room("K7QX").state.players == []
