from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

HUB = 'gamehub' 
logger = logging.getLogger(__name__)


def _connection_parts() -> tuple[str, str] | None:
    value = os.environ.get('AzureSignalRConnectionString', '')
    parts = dict(item.split('=', 1) for item in value.split(';') if '=' in item)
    endpoint = parts.get('Endpoint', '').rstrip('/')
    key = parts.get('AccessKey', '')
    try:
        parsed = urlsplit(endpoint)
    except ValueError:
        return None
    if parsed.scheme != 'https' or not parsed.hostname or not key:
        return None
    return endpoint, key


def realtime_available() -> bool:
    return _connection_parts() is not None


def _base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b'=').decode('ascii')


def _make_jwt(
    audience: str,
    access_key: str,
    now: int | None = None,
    *,
    ttl_seconds: int = 60,
    extra_claims: dict[str, str] | None = None,
) -> str:
    """Azure SignalR REST API requires an HS256 token scoped to the request URL."""
    timestamp = int(time.time()) if now is None else now
    header = _base64url(json.dumps({'alg': 'HS256', 'typ': 'JWT'}, separators=(',', ':')).encode())
    claims: dict[str, str | int] = {'aud': audience, 'exp': timestamp + ttl_seconds}
    if extra_claims:
        claims.update(extra_claims)
    payload = _base64url(json.dumps(claims, separators=(',', ':')).encode())
    signing_input = f'{header}.{payload}'
    signature = hmac.new(access_key.encode('utf-8'), signing_input.encode('ascii'), hashlib.sha256).digest()
    return f'{signing_input}.{_base64url(signature)}'


def negotiate_client(player_id: str, now: int | None = None) -> dict[str, str] | None:
    """Mint a SignalR client endpoint and user-scoped JWT after authenticating the caller."""
    config = _connection_parts()
    if not config:
        return None
    endpoint, key = config
    client_url = f'{endpoint}/client/?hub={quote(HUB, safe="")}'
    token = _make_jwt(
        client_url,
        key,
        now=now,
        ttl_seconds=3600,
        extra_claims={'nameid': player_id},
    )
    return {'url': client_url, 'accessToken': token}


def _request(method: str, path: str, body: dict | None = None, query: dict | None = None) -> bool:
    config = _connection_parts()
    if not config:
        return False
    endpoint, key = config
    url = f'{endpoint}/api/v1/hubs/{quote(HUB, safe="")}{path}'
    full_url = url + (f'?{urlencode(query)}' if query else '')
    data = json.dumps(body, separators=(',', ':')).encode() if body is not None else None
    request = Request(
        full_url,
        method=method,
        data=data,
        headers={
            'Authorization': f'Bearer {_make_jwt(url, key)}',
            'Content-Type': 'application/json',
        },
    )
    try:
        with urlopen(request, timeout=1.5) as response:
            return response.status in (200, 201, 202, 204)
    except (OSError, ValueError) as exc:
        logger.warning('SignalR %s failed (%s); HTTP polling is unaffected.', method, type(exc).__name__)
        return False


def subscribe_player(session_code: str, player_id: str) -> bool:
    """Add a server-authenticated user's SignalR ID to this one room."""
    path = f'/groups/{quote(session_code, safe="")}/users/{quote(player_id, safe="")}'
    return _request('PUT', path, query={'ttl': 3600})


def unsubscribe_player(session_code: str, player_id: str) -> bool:
    """Revoke SignalR group membership on a successful lobby leave."""
    path = f'/groups/{quote(session_code, safe="")}/users/{quote(player_id, safe="")}'
    return _request('DELETE', path)


def notify_room_changed(session_code: str, reason: str, state_version: int | None = None) -> bool:
    """Never send roster, tokens, hidden prompts or musical patterns to SignalR."""
    event = {'session_code': session_code, 'reason': reason}
    if state_version is not None:
        event['state_version'] = state_version
    path = f'/groups/{quote(session_code, safe="")}'
    return _request('POST', path, {'target': 'roomChanged', 'arguments': [event]})


class GameNotifications:
    """Deliver the existing gameplay messages without failing persisted HTTP operations."""

    def set(self, value: str) -> None:
        for message in json.loads(value):
            path = f'/groups/{quote(message["groupName"], safe="")}'
            _request('POST', path, {'target': message['target'], 'arguments': message['arguments']})
