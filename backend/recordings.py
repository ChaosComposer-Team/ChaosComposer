"""Private short recording blobs, scoped to a room and chain."""
import os
import re
from datetime import datetime, timezone
from threading import Lock
from uuid import uuid4

import azure.functions as func
from azure.core.exceptions import AzureError, ResourceNotFoundError
from azure.identity import AzureCliCredential, ManagedIdentityCredential
from azure.storage.blob import BlobServiceClient, ContentSettings

from game.ending import ENDGAME_PHASES, active_chain_id
from game.lifecycle import get_player_assignment
from game.state import GamePhase
from pattern_store import CosmosStoreError, json_error

MAX_BYTES = 2 * 1024 * 1024
RECORDING_ID = re.compile(r"[0-9a-f]{32}")
AUDIO_TYPES = {"audio/webm", "audio/ogg", "audio/mp4"}

_blob_clients: dict[tuple[str, str | None, bool], BlobServiceClient] = {}
_blob_clients_lock = Lock()


def _get_blob_service_client(endpoint: str) -> BlobServiceClient:
    is_azure = bool(os.getenv("WEBSITE_SITE_NAME"))
    client_id = os.getenv("AZURE_CLIENT_ID") if is_azure else None
    key = (endpoint, client_id, is_azure)
    with _blob_clients_lock:
        client = _blob_clients.get(key)
        if client is None:
            credential = (ManagedIdentityCredential(client_id=client_id)
                          if is_azure else AzureCliCredential())
            client = BlobServiceClient(endpoint, credential=credential)
            _blob_clients[key] = client
        return client


def blob_for(code, chain, recording_id):
    endpoint = os.getenv("RECORDINGS_BLOB_ENDPOINT", "")
    container = os.getenv("RECORDINGS_BLOB_CONTAINER", "")
    if not re.fullmatch(r"https://[a-z0-9]+\.blob\.core\.windows\.net/?", endpoint) or not container:
        raise CosmosStoreError("Recording storage is not configured")
    return _get_blob_service_client(endpoint).get_blob_client(container, f"{code}/{chain}/{recording_id}")


def authenticate_recording(req, code, room_repo):
    from gameplay_service import authenticate_player, room_doc_to_game_state
    room = room_repo.get_room(code)
    if room is None:
        return json_error("not_found", "Room not found.", 404)
    auth = authenticate_player(req, room)
    if isinstance(auth, func.HttpResponse):
        return auth
    game = room_doc_to_game_state(room)
    if auth[0] not in game.player_order:
        return json_error("forbidden", "Not an active player.", 403)
    return game, auth[0]


def valid_audio(mime, body):
    return bool(body) and len(body) <= MAX_BYTES and (
        (mime == "audio/webm" and body.startswith(b"\x1a\x45\xdf\xa3"))
        or (mime == "audio/ogg" and body.startswith(b"OggS"))
        or (mime == "audio/mp4" and body[4:8] == b"ftyp")
    )


def upload_recording(req, code, room_repo):
    from gameplay_service import deadline_expired
    try:
        auth = authenticate_recording(req, code, room_repo)
        if isinstance(auth, func.HttpResponse):
            return auth
        game, player = auth
        if (game.phase != GamePhase.COMPOSING or player in game.submitted_player_ids
                or deadline_expired(game, datetime.now(timezone.utc))):
            return json_error("conflict", "Recording upload is only available while composing.", 409)
        body = req.get_body()
        mime = req.headers.get("Content-Type", "").split(";")[0].lower()
        if not valid_audio(mime, body):
            return json_error("invalid_audio", "Choose a supported audio recording under 2 MB.", 422)
        chain = get_player_assignment(game, player)
        recording_id = uuid4().hex
        blob_for(code, chain, recording_id).upload_blob(
            body, overwrite=False, content_settings=ContentSettings(content_type=mime),
            metadata={"player": player, "round": str(game.current_round)},
        )
        return func.HttpResponse(f'{{"recording_id":"{recording_id}"}}', mimetype="application/json",
                                 headers={"Cache-Control": "no-store"})
    except (AzureError, CosmosStoreError):
        return json_error("recording_unavailable", "Recording storage is unavailable.", 503)


def download_recording(req, code, chain, recording_id, room_repo, chain_repo):
    if not RECORDING_ID.fullmatch(recording_id):
        return json_error("not_found", "Recording not found.", 404)
    try:
        auth = authenticate_recording(req, code, room_repo)
        if isinstance(auth, func.HttpResponse):
            return auth
        game, player = auth
        if chain not in game.chain_ids:
            return json_error("not_found", "Recording not found.", 404)
        composing = game.phase == GamePhase.COMPOSING and get_player_assignment(game, player) == chain
        ending = game.phase in ENDGAME_PHASES and active_chain_id(game) == chain
        if not (composing or ending or game.phase == GamePhase.FINISHED):
            return json_error("forbidden", "Recording is not available in this stage.", 403)
        doc = chain_repo.get_chain(code, chain) or {}
        versions = doc.get("versions", [])
        visible = versions if game.phase in {GamePhase.PROMPT_REVEAL, GamePhase.VOTING, GamePhase.FINISHED} else versions[-1:]
        referenced = any(recording_id in v["pattern"].get("recordings", []) for v in visible)
        blob = blob_for(code, chain, recording_id)
        props = blob.get_blob_properties()
        own = composing and props.metadata.get("player") == player and props.metadata.get("round") == str(game.current_round)
        if not (referenced or own):
            return json_error("not_found", "Recording not found.", 404)
        mime = props.content_settings.content_type
        if props.size > MAX_BYTES or mime not in AUDIO_TYPES:
            return json_error("invalid_audio", "Recording is invalid.", 422)
        return func.HttpResponse(blob.download_blob().readall(), mimetype=mime,
                                 headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    except ResourceNotFoundError:
        return json_error("not_found", "Recording not found.", 404)
    except (AzureError, CosmosStoreError):
        return json_error("recording_unavailable", "Recording storage is unavailable.", 503)


def validate_recording_refs(code, chain, player, round_number, ids, chain_repo):
    if not ids:
        return
    previous = (chain_repo.get_chain(code, chain) or {}).get("versions", [])
    inherited = set(previous[round_number - 2]["pattern"].get("recordings", [])) if round_number > 1 and len(previous) >= round_number - 1 else set()
    try:
        for recording_id in set(ids) - inherited:
            props = blob_for(code, chain, recording_id).get_blob_properties()
            if props.metadata.get("player") != player or props.metadata.get("round") != str(round_number):
                raise ValueError("Recording does not belong to the submitting player and round")
    except ResourceNotFoundError as exc:
        raise ValueError("Recording not found") from exc
    except AzureError as exc:
        raise CosmosStoreError("Recording storage is unavailable") from exc
