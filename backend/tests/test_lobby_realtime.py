import base64
import json
from unittest.mock import patch

from lobby_realtime import (
    GameNotifications,
    _make_jwt, negotiate_client, notify_room_changed, realtime_available,
    subscribe_player, unsubscribe_player,
)


def decode_segment(segment):
    return json.loads(base64.urlsafe_b64decode(segment + '=' * (-len(segment) % 4)))


def test_jwt_audience_and_expiry():
    token = _make_jwt('https://demo.service.signalr.net/api/v1/hubs/gamehub', 'secret', now=100)
    header, claims, signature = token.split('.')
    assert decode_segment(header)['alg'] == 'HS256'
    assert decode_segment(claims) == {
        'aud': 'https://demo.service.signalr.net/api/v1/hubs/gamehub', 'exp': 160,
    }
    assert signature


def test_not_configured_means_no_remote_requests(monkeypatch):
    monkeypatch.delenv('AzureSignalRConnectionString', raising=False)
    assert realtime_available() is False
    with patch('lobby_realtime.urlopen') as mock:
        assert notify_room_changed('ABCD', 'player_joined') is False
        assert subscribe_player('ABCD', 'p123') is False
        mock.assert_not_called()


def test_room_scoped_notifications_and_group_membership(monkeypatch):
    monkeypatch.setenv(
        'AzureSignalRConnectionString',
        'Endpoint=https://demo.service.signalr.net;AccessKey=secret;Version=1.0;',
    )
    records = []

    class FakeResponse:
        status = 202
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass

    def fake_open(request, timeout):
        records.append((request, timeout))
        return FakeResponse()

    with patch('lobby_realtime.urlopen', side_effect=fake_open):
        assert realtime_available() is True
        assert subscribe_player('ABCD', 'player123') is True
        assert notify_room_changed('ABCD', 'readiness_changed', 5) is True
        assert unsubscribe_player('ABCD', 'player123') is True

    assert len(records) == 3
    assert records[0][0].get_method() == 'PUT'
    assert records[0][0].full_url.endswith('/groups/ABCD/users/player123?ttl=3600')
    assert records[1][0].get_method() == 'POST'
    assert records[1][0].full_url.endswith('/api/v1/hubs/gamehub/groups/ABCD')
    assert json.loads(records[1][0].data) == {
        'target': 'roomChanged',
        'arguments': [{'session_code': 'ABCD', 'reason': 'readiness_changed', 'state_version': 5}],
    }
    token = records[0][0].get_header('Authorization').split(' ', 1)[1]
    assert decode_segment(token.split('.')[1])['aud'].endswith('/groups/ABCD/users/player123')
    assert records[2][0].get_method() == 'DELETE'
    assert records[2][0].full_url.endswith('/groups/ABCD/users/player123')


def test_notification_failure_never_breaks_http_flow(monkeypatch):
    monkeypatch.setenv(
        'AzureSignalRConnectionString',
        'Endpoint=https://demo.service.signalr.net;AccessKey=secret;',
    )
    with patch('lobby_realtime.urlopen', side_effect=OSError('service down')):
        assert notify_room_changed('ABCD', 'player_left') is False
        GameNotifications().set(json.dumps([{"groupName": "ABCD", "target": "stateChanged", "arguments": [{"state_version": 5}]}]))


def test_negotiate_client_mints_user_scoped_jwt(monkeypatch):
    monkeypatch.delenv('AzureSignalRConnectionString', raising=False)
    assert negotiate_client('player123', now=100) is None

    monkeypatch.setenv(
        'AzureSignalRConnectionString',
        'Endpoint=https://demo.service.signalr.net;AccessKey=secret;Version=1.0;',
    )
    info = negotiate_client('player123', now=100)
    assert info is not None
    assert info['url'] == 'https://demo.service.signalr.net/client/?hub=gamehub'
    header, claims, signature = info['accessToken'].split('.')
    assert decode_segment(header)['alg'] == 'HS256'
    assert decode_segment(claims) == {
        'aud': 'https://demo.service.signalr.net/client/?hub=gamehub',
        'exp': 3700,
        'nameid': 'player123',
    }
    assert signature
