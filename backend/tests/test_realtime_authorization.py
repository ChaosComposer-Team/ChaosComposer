import hashlib
import json
from unittest.mock import Mock

import azure.functions as func
import pytest

import function_app
from models import SessionState
from player_service import StoredRoom


@pytest.fixture
def realtime(monkeypatch):
    room = StoredRoom(
        state=SessionState(session_code="K7QX", status="lobby", state_version=0,
                           current_round=0, total_rounds=0, prompted_player_ids=[], submitted_player_ids=[],
                           players=[{"player_id": "p1", "name": "Player", "is_host": True, "is_ready": True}]),
        token_hashes={"p1": hashlib.sha256(b"test-token").hexdigest()}, etag="revision",
    )
    repo = Mock()
    repo.get_room.side_effect = lambda code: room if code == "K7QX" else None
    monkeypatch.setattr(function_app, "get_room_repository", lambda: repo)
    monkeypatch.setattr(function_app, "realtime_available", lambda: True)
    subscribe = Mock(return_value=True)
    negotiate = Mock(return_value={"url": "https://demo.service.signalr.net/client/?hub=gamehub", "accessToken": "test-access"})
    monkeypatch.setattr(function_app, "subscribe_player", subscribe)
    monkeypatch.setattr(function_app, "negotiate_client", negotiate)
    functions = {
        name: getattr(function_app, name).build().get_user_function()
        for name in ("lobby_negotiate", "lobby_subscribe")
    }
    return functions, subscribe, negotiate


def request(token="test-token", code="K7QX", player="p1"):
    return func.HttpRequest(method="POST", url="/api/realtime", body=b"",
                            route_params={"session_code": code}, params={"player_id": player},
                            headers={"X-Player-Token": token})


@pytest.mark.parametrize("token,code,player,status", [
    ("", "K7QX", "p1", 401), ("wrong", "K7QX", "p1", 401),
    ("test-token", "ABCD", "p1", 404), ("test-token", "K7QX", "other", 403),
])
def test_negotiate_never_returns_credentials_to_unauthorised_player(realtime, token, code, player, status):
    functions, _, negotiate = realtime
    response = functions["lobby_negotiate"](request(token, code, player))
    assert response.status_code == status
    assert b"test-access" not in response.get_body()
    negotiate.assert_not_called()


def test_negotiate_returns_only_client_credentials_and_subscription_uses_authenticated_identity(realtime):
    functions, subscribe, negotiate = realtime
    response = functions["lobby_negotiate"](request())
    assert json.loads(response.get_body()) == {
        "url": "https://demo.service.signalr.net/client/?hub=gamehub",
        "accessToken": "test-access",
    }
    negotiate.assert_called_once_with("p1")
    bindings = function_app.lobby_negotiate.build().get_bindings()
    assert not any(binding.type == "signalRConnectionInfo" for binding in bindings)
    assert functions["lobby_subscribe"](request(player="other")).status_code == 200
    subscribe.assert_called_once_with("K7QX", "p1")


@pytest.mark.parametrize("token,code,status", [("wrong", "K7QX", 401), ("test-token", "ABCD", 404)])
def test_unauthorised_subscriptions_never_change_group_membership(realtime, token, code, status):
    functions, subscribe, _ = realtime
    assert functions["lobby_subscribe"](request(token, code)).status_code == status
    subscribe.assert_not_called()
