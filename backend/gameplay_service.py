"""Maps game state to room, auth, and Pattern/SignalR endpoints."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import hmac
import json
from threading import Lock
from typing import Any, Protocol
from uuid import uuid4

from azure.core import MatchConditions
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosResourceNotFoundError,
)
import azure.functions as func
from pydantic import ValidationError
from ai_service import AIError, AIFilteredError
from prompt_moderation import moderate_prompt, validate_prompt
import game_usage

from ai_prompts import suggest_prompts
from game.lifecycle import (
    MIN_PLAYERS,
    allowed_relay_circles,
    begin_round_transition,
    complete_round_transition,
    end_game,
    get_player_assignment,
    reset_game_for_play_again,
    start_ai_secret_composing,
    start_game,
    start_composing
)
from game.ending import ENDGAME_PHASES, guessed_player_ids, progress_ending, set_reveal_tempos, voted_player_ids
from game.pause import pause_game, resume_game
from game.realtime import build_state_changed_message, emit_signalr_messages
from game.state import GamePhase, GameState
from models import (
    AssignmentResponse,
    EndGameRequest,
    GameMode,
    GameStatus,
    PauseRequest,
    PlayAgainRequest,
    PlayerInfo,
    SessionState,
    SubmitPatternRequest,
    MAX_PLAYERS,
    StartGameRequest,
    AdvanceRoundRequest,
    SubmitPromptRequest,
    MusicalPattern, parse_musical_pattern,
    PromptSuggestionsRequest,
    PatternTrack,
    STEPS_PER_BAR,
)
from pattern_store import (
    ChainRepository,
    ConflictError,
    CosmosStoreError,
    NotFoundError,
    cosmos_operation,
    get_chain_assignment_for_round,
    get_chain_repository,
    get_session_reveal,
    json_error,
    record_pattern_submission,
    create_chain_document,
)


class StaleRoomError(ConflictError):
    """The room document changed in Cosmos DB after it was read."""

class RoomRepository(Protocol):
    def get_room(self, session_code: str) -> dict[str, Any] | None: ...
    def save_room(self, room_doc: dict[str, Any]) -> None: ...

class _InMemoryRoomDoc(dict):
    """Dict-compatible room document that also exposes StoredRoom properties."""
    def __init__(self, data: dict[str, Any]) -> None:
        super().__init__(data)
        self._cached_state: SessionState | None = None

    @property
    def state(self) -> SessionState:
        if self._cached_state is None:
            self._cached_state = SessionState.model_validate(self["state"])
        return self._cached_state

    @property
    def token_hashes(self) -> dict[str, str]:
        return self.setdefault("token_hashes", {})

    @property
    def etag(self) -> str:
        return str(self.get("_etag", ""))


class InMemoryRoomRepository:
    def __init__(self) -> None:
        self._store: dict[str, dict[str, Any]] = {}
        self._lock = Lock()
        self._revision = 0

    def get_room(self, session_code: str) -> dict[str, Any] | None:
        with self._lock:
            doc = self._store.get(session_code)
            return _InMemoryRoomDoc(deepcopy(doc)) if doc is not None else None

    def save_room(self, room_doc: dict[str, Any]) -> None:
        room_id = room_doc["roomId"]
        with self._lock:
            current = self._store.get(room_id, {})
            if current.get("_etag") != room_doc.get("_etag"):
                if "_etag" not in room_doc:
                    raise ConflictError("Room already exists.")
                raise StaleRoomError("Room state changed concurrently.")
            self._revision += 1
            self._store[room_id] = {**deepcopy(dict(room_doc)), "_etag": str(self._revision)}

    def create_if_absent(self, room: Any) -> None:
        code = room.state.session_code
        with self._lock:
            if code in self._store:
                raise ConflictError("Room already exists.")
            self._revision += 1
            self._store[code] = {
                "id": "room",
                "roomId": code,
                "type": "room",
                "state": room.state.model_dump(mode="json"),
                "token_hashes": dict(room.token_hashes),
                "_etag": str(self._revision),
            }

    def replace_room(self, room: Any) -> None:
        from player_service import VersionConflict
        code = room.state.session_code
        with self._lock:
            current = self._store.get(code)
            if current is None:
                raise NotFoundError("Room not found.")
            if current.get("_etag") != room.etag:
                raise VersionConflict("Room state changed concurrently.")
            self._revision += 1
            updated = deepcopy(current)
            updated["state"] = room.state.model_dump(mode="json")
            updated["token_hashes"] = dict(room.token_hashes)
            updated["_etag"] = str(self._revision)
            self._store[code] = updated

    save_if_unchanged = replace_room

class CosmosRoomRepository:
    def __init__(self, container_client: Any) -> None:
        self._container = container_client
    def get_room(self, session_code: str) -> dict[str, Any] | None:
        with cosmos_operation():
            try:
                document = self._container.read_item(item="room", partition_key=session_code)
            except CosmosResourceNotFoundError as exc:
                if getattr(exc, "sub_status", None) not in (None, 0):
                    raise
                self._container.read()
                return None
        if document.get("type") != "room":
            return None
        if not document.get("_etag") or document["_etag"] == "*":
            raise CosmosStoreError("Cosmos returned a room document without a valid ETag.")
        game_usage.note_room(document)
        return document
    def save_room(self, room_doc: dict[str, Any]) -> None:
        etag = room_doc.get("_etag")
        if not etag or etag == "*":
            raise CosmosStoreError("Conditional room replacement requires a valid ETag.")
        ended = game_usage.game_ended(room_doc)
        body = {
            k: v
            for k, v in room_doc.items()
            if k not in {"_etag", "_rid", "_self", "_attachments", "_ts"}
        }
        with cosmos_operation():
            try:
                self._container.replace_item(
                    item="room",
                    body=body,
                    etag=etag,
                    match_condition=MatchConditions.IfNotModified,
                    retry_write=0,
                )
            except CosmosAccessConditionFailedError:
                raise StaleRoomError("Room state changed concurrently.") from None
        if ended:
            game_usage.logger.info(ended)

    def expired_room_codes(self, now: datetime) -> list[str]:
        # The default Cosmos indexing policy covers type, status and deadline.
        # Limit each pass; the next timer invocation handles remaining rooms.
        with cosmos_operation():
            return list(self._container.query_items(
                query="""SELECT TOP 24 VALUE c.roomId FROM c
                    WHERE c.type = 'room' AND NOT IS_DEFINED(c.paused_at) AND (
                        (c.state.status IN ('prompt_submission', 'composing',
                            'listening', 'guessing', 'guess_reveal', 'prompt_reveal', 'voting')
                            AND c.state.round_deadline <= @now)
                        OR c.state.status = 'transitioning')
                    ORDER BY c.state.round_deadline""",
                parameters=[{"name": "@now", "value": now.isoformat()}],
                enable_cross_partition_query=True,
                max_item_count=24,
            ))


def get_room_repository() -> CosmosRoomRepository:
    return CosmosRoomRepository(get_chain_repository().container_client)


def _parse_dt(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _resolve_host_id(room_doc: dict[str, Any], players: list[dict[str, Any]]) -> str:
    active_ids = {str(p.get("player_id") or p["id"]) for p in players}
    for player in players:
        if player.get("is_host"):
            return str(player.get("player_id") or player["id"])
    if room_doc.get("host_id") and (not active_ids or str(room_doc["host_id"]) in active_ids):
        return str(room_doc["host_id"])
    return str(players[0].get("player_id") or players[0]["id"]) if players else ""


def room_doc_to_game_state(room_doc: dict[str, Any]) -> GameState:
    state_block = room_doc.get("state") or room_doc
    players = list(state_block.get("players", []))
    active_ids = {str(p.get("player_id") or p["id"]) for p in players}
    raw_player_order = list(room_doc.get("player_order", []))
    raw_phase = str(state_block.get("status") or room_doc.get("phase") or "lobby").lower()
    raw_deadline = state_block.get("round_deadline") or room_doc.get("round_deadline")
    departed = set(room_doc.get("departed_player_ids", []))
    if raw_phase != "lobby" and active_ids and raw_player_order:
        departed.update(pid for pid in raw_player_order if pid not in active_ids)
    return GameState(
        id=room_doc["roomId"],  
        host_id=_resolve_host_id(room_doc, players),
        phase=GamePhase(raw_phase),
        round_index=room_doc.get("round_index"),
        relay_circles=int(state_block.get("relay_circles", room_doc.get("relay_circles", 1))),
        game_mode=str(state_block.get("game_mode", room_doc.get("game_mode", "player_created"))),
        challenge_theme=state_block.get("challenge_theme", room_doc.get("challenge_theme")),
        bars=int(state_block.get("bars", room_doc.get("bars", 1))),  # Older rooms are always one bar.
        prompt_matching=bool(state_block.get("prompt_matching", True)),
        player_order=raw_player_order,
        chain_ids=list(room_doc.get("chain_ids", [])),
        initial_assignments=dict(room_doc.get("initial_assignments", {})),
        prompt_chain_ids=dict(room_doc.get("prompt_chain_ids", {})),
        submitted_player_ids=set(state_block.get("submitted_player_ids", [])),
        departed_player_ids=departed,
        state_version=int(state_block.get("state_version", 0)),
        round_started_at=_parse_dt(room_doc.get("round_started_at")),
        round_deadline=_parse_dt(raw_deadline),
        paused_at=_parse_dt(room_doc.get("paused_at")),
        endgame=deepcopy(room_doc.get("endgame", {})),
        game_number=int(room_doc.get("game_number", 1)),
    )


def apply_game_state_to_room_doc(room_doc: dict[str, Any], game: GameState) -> dict[str, Any]:
    updated = deepcopy(room_doc)
    deadline_iso = game.round_deadline.isoformat() if game.round_deadline is not None else None
    started_iso = game.round_started_at.isoformat() if game.round_started_at is not None else None
    state_block = updated.setdefault("state", {})
    state_block["session_code"] = game.id
    state_block["status"] = game.phase.value
    state_block["state_version"] = game.state_version
    state_block["current_round"] = game.current_round
    state_block["total_rounds"] = game.total_rounds
    state_block["relay_circles"] = game.relay_circles
    state_block["game_mode"] = game.game_mode
    state_block["challenge_theme"] = game.challenge_theme
    state_block["bars"] = game.bars
    state_block["prompt_matching"] = game.prompt_matching
    state_block["prompted_player_ids"] = sorted(game.prompt_chain_ids.keys())
    state_block["submitted_player_ids"] = sorted(game.submitted_player_ids)
    state_block["guessed_player_ids"] = guessed_player_ids(game)
    state_block["voted_player_ids"] = voted_player_ids(game)
    state_block["round_started_at"] = started_iso
    state_block["round_deadline"] = deadline_iso
    state_block["paused_at"] = game.paused_at.isoformat() if game.paused_at is not None else None
    state_block["ended_early"] = bool(game.endgame.get("ended_early"))
    state_block["abandon_reason"] = game.endgame.get("abandon_reason")
    updated["phase"] = game.phase.value.upper()
    updated["host_id"] = game.host_id
    updated["round_index"] = game.round_index
    updated["relay_circles"] = game.relay_circles
    updated["game_mode"] = game.game_mode
    updated["challenge_theme"] = game.challenge_theme
    updated["bars"] = game.bars
    updated["player_order"] = list(game.player_order)
    updated["departed_player_ids"] = sorted(game.departed_player_ids)
    updated["chain_ids"] = list(game.chain_ids)
    updated["initial_assignments"] = dict(game.initial_assignments)
    updated["prompt_chain_ids"] = dict(game.prompt_chain_ids)
    updated["round_started_at"] = started_iso
    updated["game_number"] = game.game_number
    # Only paused rooms have this top-level property, so the expiry query can leave them out.
    updated.pop("paused_at", None)
    if game.paused_at is not None:
        updated["paused_at"] = game.paused_at.isoformat()
    if game.endgame:
        updated["endgame"] = deepcopy(game.endgame)
    else:
        updated.pop("endgame", None)
    return updated


def build_session_state(room_doc: dict[str, Any], game: GameState) -> SessionState:
    """Builds the member-safe SessionState response (never leaks token_hashes)."""
    state_block = room_doc.get("state") or room_doc
    players = [
        PlayerInfo(
            player_id=p.get("player_id") or p["id"],
            name=p["name"],
            is_host=bool(p.get("is_host", (p.get("player_id") or p["id"]) == game.host_id)),
            is_ready=bool(p.get("is_ready", False)),
        )
        for p in state_block.get("players", [])
    ]
    return SessionState(
        session_code=game.id,
        status=GameStatus(game.phase.value),
        state_version=game.state_version,
        max_players=int(state_block.get("max_players", MAX_PLAYERS)),
        relay_circles=game.relay_circles,
        game_mode=GameMode(game.game_mode),
        challenge_theme=game.challenge_theme,
        bars=game.bars,
        prompt_matching=game.prompt_matching,
        current_round=game.current_round,
        total_rounds=game.total_rounds,
        players=players,
        prompted_player_ids=sorted(game.prompt_chain_ids.keys()),
        submitted_player_ids=sorted(game.submitted_player_ids),
        guessed_player_ids=guessed_player_ids(game),
        voted_player_ids=voted_player_ids(game),
        round_started_at=game.round_started_at,
        round_deadline=game.round_deadline,
        paused_at=game.paused_at,
        ended_early=bool(game.endgame.get("ended_early")),
        abandon_reason=game.endgame.get("abandon_reason"),
    )


def authenticate_player(
    req: func.HttpRequest,
    room_doc: dict[str, Any],
) -> tuple[str, str] | func.HttpResponse:
    """Validates X-Player-Token against SHA-256 token_hashes (matching player_service.py)."""
    token = req.headers.get("X-Player-Token", "").strip()
    if not token:
        return json_error("unauthorized", "Missing X-Player-Token header.", 401)

    state_block = room_doc.get("state") or room_doc
    token_hashes = room_doc.get("token_hashes") or {}
    provided_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    for player in state_block.get("players", []):
        player_id = player.get("player_id") or player["id"]
        saved_hash = token_hashes.get(player_id)
        if isinstance(saved_hash, str) and hmac.compare_digest(saved_hash, provided_hash):
            return player_id, player["name"]

    return json_error("unauthorized", "Invalid X-Player-Token for this room.", 401)

def _is_exact_persisted_retry(
    chain_repo: ChainRepository,
    session_code: str,
    player_id: str,
    submit_req: SubmitPatternRequest,
) -> bool:
    """Checks if an older round's submission_id was already accepted with identical content."""
    chain_doc = chain_repo.get_chain(session_code, submit_req.chain_id)
    if chain_doc is None:
        return False
    incoming_pattern = submit_req.pattern.model_dump()
    for existing in chain_doc.get("versions", []):
        if existing["submission_id"] == submit_req.submission_id and not existing.get("automatically_generated", False):
            if (
                existing["player_id"] == player_id
                and existing["round"] == submit_req.expected_round
                and existing["pattern"] == incoming_pattern
            ):
                return True
            raise ConflictError("Conflicting reuse of submission_id with different data.")
    return False


FALLBACK_PROMPT = "Compose a musical adventure through a mysterious world."


def deadline_expired(game: GameState, now: datetime) -> bool:
    return game.paused_at is None and game.round_deadline is not None and game.round_deadline <= now


def _prompt_chain_id(game: GameState, player_id: str) -> str:
    idx = game.player_order.index(player_id) + 1
    if game.game_number <= 1:
        return f"chain_{idx}"
    return f"g{game.game_number}_chain_{idx}"


def _reconcile_prompts(game: GameState, chain_repo: ChainRepository, expired: bool) -> list[dict[str, Any]]:
    active_players = [pid for pid in game.player_order if pid not in game.departed_player_ids]
    previous = len(game.prompt_chain_ids)
    for player_id in active_players:
        chain_id = game.prompt_chain_ids.get(player_id) or _prompt_chain_id(game, player_id)
        chain = chain_repo.get_chain(game.id, chain_id)
        if chain is None and expired:
            try:
                create_chain_document(chain_repo, game.id, chain_id, FALLBACK_PROMPT, automatically_generated=True)
            except ConflictError:
                # A concurrent genuine submission or timer won the create.
                if chain_repo.get_chain(game.id, chain_id) is None:
                    raise
            chain = chain_repo.get_chain(game.id, chain_id)
        if chain is not None:
            game.prompt_chain_ids[player_id] = chain_id
        elif player_id in game.prompt_chain_ids:
            raise ConflictError("A recorded prompt chain is missing.")
    added = len(game.prompt_chain_ids) - previous
    game.state_version += added
    if not game.paused_at and len(active_players) >= MIN_PLAYERS and set(active_players).issubset(set(game.prompt_chain_ids)):
        start_composing(game)
        return [build_state_changed_message(game, "composing_started")]
    return [build_state_changed_message(game, "prompt_submitted")] if added else []


def _reconcile_patterns(game: GameState, room_doc: dict[str, Any], chain_repo: ChainRepository, expired: bool) -> list[dict[str, Any]]:
    recovering = game.phase == GamePhase.TRANSITIONING
    if recovering:
        game.phase = GamePhase.COMPOSING  # Resolve the interrupted round's assignments.
    previous = set(game.submitted_player_ids)
    persisted = set()
    tempos = {}
    player_names = {
        (p.get("player_id") or p["id"]): p["name"]
        for p in (room_doc.get("state") or room_doc).get("players", [])
    }
    for player_id in game.player_order:
        should_fill = expired or player_id in game.departed_player_ids
        chain_id = get_player_assignment(game, player_id)
        chain = chain_repo.get_chain(game.id, chain_id)
        if chain is None:
            raise NotFoundError(f"Chain '{chain_id}' not found.")
        versions = chain["versions"]
        if len(versions) < game.current_round - 1:
            raise ConflictError("A previous round's pattern version is missing.")
        if len(versions) < game.current_round and should_fill:
            pattern = (
                MusicalPattern(tempo=120, step_count=STEPS_PER_BAR * game.bars,
                               tracks=[PatternTrack(instrument="kick", steps=[False] * STEPS_PER_BAR * game.bars)])
                if game.current_round == 1 else parse_musical_pattern(versions[game.current_round - 2]["pattern"])
            )
            request = SubmitPatternRequest(
                chain_id=chain_id, expected_round=game.current_round,
                submission_id=f"timeout:{game.current_round}:{chain_id}", pattern=pattern,
            )
            try:
                record_pattern_submission(
                    chain_repo, game.id, player_id,
                    player_names.get(player_id, "Departed player"),
                    request, automatically_generated=True,
                )
            except ConflictError:
                # Conditional append gives a racing genuine submission precedence if it persisted first.
                winner = chain_repo.get_chain(game.id, chain_id)
                if winner is None or len(winner["versions"]) < game.current_round:
                    raise
            chain = chain_repo.get_chain(game.id, chain_id)
            if chain is None:
                raise NotFoundError(f"Chain '{chain_id}' not found.")
            versions = chain["versions"]
        if len(versions) >= game.current_round:
            version = versions[game.current_round - 1]
            if version["round"] != game.current_round or version["player_id"] != player_id:
                raise ConflictError("Persisted version does not match the round assignment.")
            persisted.add(player_id)
            tempos[chain_id] = [saved["pattern"]["tempo"] for saved in versions]
    if previous - persisted:
        raise ConflictError("A recorded pattern version is missing.")
    game.submitted_player_ids = persisted
    added = len(persisted - previous)
    game.state_version += added
    if not game.paused_at and game.submitted_player_ids == set(game.player_order):
        events = []
        if recovering:
            game.phase = GamePhase.TRANSITIONING
        else:
            begin_round_transition(game)
            events.append(build_state_changed_message(game, "round_transitioning"))
        complete_round_transition(game)
        if game.phase == GamePhase.LISTENING:
            # The final round reads every chain, so the reveal timeline needs no extra reads.
            set_reveal_tempos(game, tempos)
        reason = "listening_started" if game.phase == GamePhase.LISTENING else "round_advanced"
        events.append(build_state_changed_message(game, reason))
        return events
    return [build_state_changed_message(game, "pattern_submitted")] if added else []


def reconcile_room(
    session_code: str,
    room_repo: RoomRepository,
    chain_repo: ChainRepository,
    *,
    expired_only: bool = False,
    now: datetime | None = None,
    expected_version: int | None = None,
) -> tuple[SessionState, list[dict[str, Any]]]:
    """Reconcile durable contributions before conditionally advancing room state.

    Each chain slot is immutable once created. A failed room save can be retried
    from those slots, including when a timer and an HTTP request overlap.
    """
    for attempt in range(5):
        room_doc = room_repo.get_room(session_code)
        if room_doc is None:
            raise NotFoundError(f"Room '{session_code}' not found.")
        game = room_doc_to_game_state(room_doc)
        if expected_version is not None and game.state_version != expected_version:
            raise StaleRoomError("Room state changed concurrently.")
        expired = deadline_expired(game, now or datetime.now(timezone.utc))
        events = []
        from game.ending import ENDGAME_PHASES, progress_ending
        if game.phase in ENDGAME_PHASES:
            if progress_ending(game, now or datetime.now(timezone.utc)):
                events = [build_state_changed_message(game, "ending_stage_changed")]
        elif game.phase == GamePhase.TRANSITIONING:
            events = _reconcile_patterns(game, room_doc, chain_repo, True)
        elif expired or not expired_only:
            if game.phase == GamePhase.PROMPT_SUBMISSION:
                events = _reconcile_prompts(game, chain_repo, expired)
            elif game.phase == GamePhase.COMPOSING:
                events = _reconcile_patterns(game, room_doc, chain_repo, expired)
        if not events:
            return build_session_state(room_doc, game), []
        updated = apply_game_state_to_room_doc(room_doc, game)
        try:
            room_repo.save_room(updated)
        except StaleRoomError:
            if attempt == 4:
                raise
            continue
        return build_session_state(updated, game), events
    raise StaleRoomError("Room state changed concurrently.")

def execute_get_assignment(
    req: func.HttpRequest,
    session_code: str,
    room_repo: RoomRepository,
    chain_repo: ChainRepository,
) -> func.HttpResponse:
    """GET /api/sessions/{session_code}/assignment"""
    try:
        room_doc = room_repo.get_room(session_code)
        if room_doc is None:
            return json_error("not_found", f"Room '{session_code}' not found.", 404)
        auth = authenticate_player(req, room_doc)
        if isinstance(auth, func.HttpResponse):
            return auth
        player_id, _ = auth
        game = room_doc_to_game_state(room_doc)
        if player_id not in game.player_order:
            return json_error("forbidden", "Player is not part of the active game roster.", 403)
        if game.phase != GamePhase.COMPOSING:
            return json_error("conflict", "Assignments are only available during composing.", 409)
        chain_id = get_player_assignment(game, player_id)
        assignment = get_chain_assignment_for_round(
            chain_repo,
            session_code,
            chain_id,
            game.current_round,
        )
        if assignment.kind == "prompt":
            assignment.bars = game.bars
        return func.HttpResponse(
            AssignmentResponse(assignment=assignment).model_dump_json(),
            status_code=200,
            mimetype="application/json",
        )
    except NotFoundError as exc:
        return json_error("not_found", str(exc), 404)
    except (ConflictError, ValueError) as exc:
        return json_error("conflict", str(exc), 409)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage is unavailable.", 503)

def execute_submit_pattern(
    req: func.HttpRequest,
    session_code: str,
    signalr_out: func.Out[str],
    room_repo: RoomRepository,
    chain_repo: ChainRepository,
) -> func.HttpResponse:
    """POST /api/sessions/{session_code}/submissions"""
    try:
        raw_body = req.get_json()
        submit_req = SubmitPatternRequest.model_validate(raw_body)
    except (ValueError, ValidationError) as exc:
        return json_error("invalid_pattern", str(exc), 422)
    try:
        room_doc = room_repo.get_room(session_code)
        if room_doc is None:
            return json_error("not_found", f"Room '{session_code}' not found.", 404)
        auth = authenticate_player(req, room_doc)
        if isinstance(auth, func.HttpResponse):
            return auth
        player_id, player_name = auth
        game = room_doc_to_game_state(room_doc)
        if player_id not in game.player_order:
            return json_error("forbidden", "Player is not part of the active game roster.", 403)
        if game.phase != GamePhase.COMPOSING or submit_req.expected_round != game.current_round:
            if _is_exact_persisted_retry(chain_repo, session_code, player_id, submit_req):
                return func.HttpResponse(
                    build_session_state(room_doc, game).model_dump_json(),
                    status_code=200,
                    mimetype="application/json",
                )
            return json_error(
                "conflict",
                "Room is not accepting submissions for the requested round.",
                409,
            )

        expected_chain_id = get_player_assignment(game, player_id)
        if submit_req.chain_id != expected_chain_id:
            return json_error(
                "conflict",
                "Submitted chain_id does not match current assignment.",
                409,
            )
        if submit_req.pattern.step_count != STEPS_PER_BAR * game.bars:
            return json_error(
                "invalid_pattern",
                f"This game uses {game.bars}-bar compositions with {STEPS_PER_BAR * game.bars} steps.",
                422,
            )

        if deadline_expired(game, datetime.now(timezone.utc)):
            if not _is_exact_persisted_retry(chain_repo, session_code, player_id, submit_req):
                return json_error("conflict", "Round deadline has passed.", 409)
        else:
            from recordings import validate_recording_refs
            validate_recording_refs(session_code, expected_chain_id, player_id, game.current_round,
                                    getattr(submit_req.pattern, "recordings", []), chain_repo)
            record_pattern_submission(chain_repo, session_code, player_id, player_name, submit_req)

        state, events = reconcile_room(session_code, room_repo, chain_repo)
        emit_signalr_messages(signalr_out, events)
        return func.HttpResponse(state.model_dump_json(), status_code=200, mimetype="application/json")
    except ValueError as exc:
        msg = str(exc)
        if "instrument" in msg.lower():
            return json_error("invalid_pattern", msg, 422)
        return json_error("conflict", msg, 409)
    except NotFoundError as exc:
        return json_error("not_found", str(exc), 404)
    except ConflictError as exc:
        return json_error("conflict", str(exc), 409)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage is unavailable.", 503)

def execute_reveal(
    req: func.HttpRequest,
    session_code: str,
    room_repo: RoomRepository,
    chain_repo: ChainRepository,
) -> func.HttpResponse:
    """GET /api/sessions/{session_code}/reveal"""
    try:
        room_doc = room_repo.get_room(session_code)
        if room_doc is None:
            return json_error("not_found", f"Room '{session_code}' not found.", 404)
        auth = authenticate_player(req, room_doc)
        if isinstance(auth, func.HttpResponse):
            return auth
        game = room_doc_to_game_state(room_doc)
        if game.phase != GamePhase.FINISHED:
            return json_error("conflict", "Game has not finished yet.", 409)
        reveal_response = get_session_reveal(chain_repo, session_code, chain_ids=game.chain_ids or None)
        return func.HttpResponse(
            reveal_response.model_dump_json(),
            status_code=200,
            mimetype="application/json",
        )
    except NotFoundError as exc:
        return json_error("not_found", str(exc), 404)
    except ConflictError as exc:
        return json_error("conflict", str(exc), 409)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage is unavailable.", 503)


_MOCK_SECRET_PROMPTS = (
    "A neon midnight chase through rain-slicked streets",
    "A quiet sunrise over an ancient floating temple",
    "A frantic clockwork factory waking up at dawn",
    "A mysterious underwater city pulsing with bioluminescence",
    "A joyful street carnival echoing across a canyon",
    "A lone astronaut drifting past a ringside nebula",
)


def default_secret_challenge_generator(count: int, theme: str | None) -> list[str]:
    """Deterministic offline generator for load tests. The app uses ai_prompts instead."""
    if theme:
        motifs = (
            "dawn awakening",
            "midnight pursuit",
            "hidden sanctuary",
            "electric storm",
            "celebration parade",
            "distant echo",
        )
        return [f"{theme}: {motifs[i]}" for i in range(count)]
    return list(_MOCK_SECRET_PROMPTS[:count])


def execute_start_game(
    req: func.HttpRequest,
    session_code,
    signalr_out,
    room_repo,
    chain_repo: ChainRepository | None = None,
    secret_challenge_generator: Any = None,
) -> func.HttpResponse:
    try:
        start_request = StartGameRequest.model_validate(req.get_json())
    except (ValueError, ValidationError) as exc:
        return json_error("invalid_req", str(exc), 422)

    try:
        room_doc = room_repo.get_room(session_code)
    except CosmosStoreError as exc:
        return json_error("storage_unavailable", "Game storage unavailable", 503)
    
    if room_doc is None:
        return json_error("not_found", f"Room {session_code} not found.", 404)

    auth = authenticate_player(req, room_doc)
    if isinstance(auth, func.HttpResponse):
        return auth

    player_id, player_name = auth
    game_state = room_doc_to_game_state(room_doc)
    state_block = room_doc.get("state") or room_doc
    players = state_block.get("players", [])
    
    if game_state.phase != GamePhase.LOBBY:
        return json_error("conflict", "Game can only be started from lobby", 409)
    if player_id != game_state.host_id:
        return json_error("forbidden", "Game can only be started by the host", 403)
    if not (MIN_PLAYERS <= len(players) <= MAX_PLAYERS and all(p.get("is_ready") for p in players)):
        return json_error("conflict", "Wrong number of players, or not all players ready.", 409)
    if start_request.relay_circles not in allowed_relay_circles(len(players)):
        return json_error("conflict", "Invalid number of relay circles for this player count.", 409)
    if game_state.state_version != start_request.expected_state_version:
        return json_error("conflict", "State was not as expected.", 409)

    game_state.player_order = [p.get("player_id") or p["id"] for p in players]
    theme = start_request.challenge_theme if start_request.game_mode == GameMode.ai_secret else None

    if start_request.game_mode == GameMode.ai_secret:
        if chain_repo is None:
            return json_error("storage_unavailable", "Chain storage unavailable.", 503)
        generator = secret_challenge_generator or default_secret_challenge_generator
        try:
            prompts = list(generator(len(players), theme))
        except Exception:
            return json_error("ai_unavailable", "Secret challenge generation is unavailable.", 503)
        cleaned_prompts = [p.strip() for p in prompts if isinstance(p, str) and p.strip()]
        if len(cleaned_prompts) != len(players) or len(set(cleaned_prompts)) != len(players):
            return json_error("ai_unavailable", "Secret challenge generator returned invalid prompts.", 503)

        chain_ids: list[str] = []
        # Chains are saved before the room. IDs unique to this attempt mean that a retried or
        # concurrent start cannot collide with, or reuse, prompts from an uncommitted attempt.
        # Only the chain IDs in the conditionally saved room are ever read by the game.
        attempt_id = uuid4().hex[:8]
        prefix = "" if game_state.game_number <= 1 else f"g{game_state.game_number}_"

        def cleanup_created_chains() -> None:
            delete = getattr(chain_repo, "delete_chain", None)
            if not callable(delete):
                return
            for created_id in chain_ids:
                try:
                    delete(session_code, created_id)
                except CosmosStoreError:
                    pass

        try:
            for pid, prompt in zip(game_state.player_order, cleaned_prompts):
                chain_id = f"{prefix}chain_{pid}_{attempt_id}"
                create_chain_document(chain_repo, session_code, chain_id, prompt, automatically_generated=True)
                chain_ids.append(chain_id)
        except CosmosStoreError:
            cleanup_created_chains()
            return json_error("storage_unavailable", "Game storage unavailable.", 503)

        start_game(
            game_state,
            player_id,
            relay_circles=start_request.relay_circles,
            game_mode=start_request.game_mode.value,
            challenge_theme=theme,
            bars=start_request.bars,
        )
        start_ai_secret_composing(game_state, chain_ids)
        event_name = "composing_started"
    else:
        cleanup_created_chains = None
        start_game(
            game_state,
            player_id,
            relay_circles=start_request.relay_circles,
            game_mode=start_request.game_mode.value,
            challenge_theme=None,
            bars=start_request.bars,
        )
        event_name = "prompt_submission_started"

    updated_room_doc = apply_game_state_to_room_doc(room_doc, game_state)
    started = game_usage.game_started(updated_room_doc)

    try:
        room_repo.save_room(updated_room_doc)
        game_usage.logger.info(started)
    except (StaleRoomError, CosmosStoreError) as exc:
        if cleanup_created_chains is not None:
            cleanup_created_chains()
        if isinstance(exc, StaleRoomError):
            return json_error("conflict", "Room state is stale.", 409)
        else:
            return json_error("storage_unavailable", "Game storage unavailable", 503)
    
    events = [build_state_changed_message(game_state, event_name)]
    emit_signalr_messages(signalr_out, events)
    return func.HttpResponse(
        build_session_state(updated_room_doc, game_state).model_dump_json(),
        status_code=200,
        mimetype="application/json",
    )


def execute_play_again(
    req: func.HttpRequest,
    session_code: str,
    signalr_out: func.Out[str],
    room_repo: RoomRepository,
) -> func.HttpResponse:
    raw_body = req.get_body()
    try:
        if raw_body and raw_body.strip():
            play_again_req = PlayAgainRequest.model_validate(req.get_json())
        else:
            play_again_req = PlayAgainRequest()
    except (ValueError, ValidationError) as exc:
        return json_error("invalid_req", str(exc), 422)

    try:
        room_doc = room_repo.get_room(session_code)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage unavailable", 503)

    if room_doc is None:
        return json_error("not_found", f"Room {session_code} not found.", 404)

    auth = authenticate_player(req, room_doc)
    if isinstance(auth, func.HttpResponse):
        return auth

    player_id, _ = auth
    game_state = room_doc_to_game_state(room_doc)
    if game_state.phase != GamePhase.FINISHED:
        return json_error("conflict", "Play again is only available after the game has finished.", 409)
    if player_id != game_state.host_id:
        return json_error("forbidden", "Only the host can start a new game.", 403)
    if play_again_req.expected_state_version is not None and game_state.state_version != play_again_req.expected_state_version:
        return json_error("conflict", "State was not as expected.", 409)

    reset_game_for_play_again(game_state, player_id)
    updated_room_doc = apply_game_state_to_room_doc(room_doc, game_state)
    state_block = updated_room_doc.setdefault("state", {})
    for player in state_block.get("players", []):
        player["is_ready"] = False

    try:
        room_repo.save_room(updated_room_doc)
    except StaleRoomError:
        return json_error("conflict", "Room state is stale.", 409)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage unavailable", 503)

    emit_signalr_messages(signalr_out, [build_state_changed_message(game_state, "room_returned_to_lobby")])
    return func.HttpResponse(
        build_session_state(updated_room_doc, game_state).model_dump_json(),
        status_code=200,
        mimetype="application/json",
    )

    
def handle_player_left_gameplay(
    session_code: str,
    leaving_player_id: str,
    room_repo: RoomRepository,
    chain_repo: ChainRepository,
) -> tuple[SessionState | None, list[dict[str, Any]]]:
    for attempt in range(5):
        room_doc = room_repo.get_room(session_code)
        if room_doc is None:
            return None, []
        game = room_doc_to_game_state(room_doc)
        if game.phase in (GamePhase.LOBBY, GamePhase.FINISHED):
            return build_session_state(room_doc, game), []
        game.departed_player_ids.add(leaving_player_id)
        remaining = [p for p in (room_doc.get("state") or room_doc).get("players", [])]
        events: list[dict[str, Any]] = []
        if len(remaining) < MIN_PLAYERS:
            end_game(game, leaving_player_id, abandon_reason="not_enough_players", system=True)
            events.append(build_state_changed_message(game, "game_abandoned"))
        else:
            if game.phase == GamePhase.PROMPT_SUBMISSION:
                events = _reconcile_prompts(game, chain_repo, expired=False)
            elif game.phase in (GamePhase.COMPOSING, GamePhase.TRANSITIONING):
                events = _reconcile_patterns(game, room_doc, chain_repo, expired=False)
            elif game.phase in ENDGAME_PHASES:
                if progress_ending(game, datetime.now(timezone.utc)):
                    events = [build_state_changed_message(game, "ending_stage_changed")]
        updated = apply_game_state_to_room_doc(room_doc, game)
        try:
            room_repo.save_room(updated)
        except StaleRoomError:
            if attempt == 4:
                raise
            continue
        return build_session_state(updated, game), events
    raise StaleRoomError("Room state changed concurrently.")


def execute_end_game(
    req: func.HttpRequest,
    session_code: str,
    signalr_out: func.Out[str],
    room_repo: RoomRepository,
) -> func.HttpResponse:
    raw_body = req.get_body()
    try:
        if raw_body and raw_body.strip():
            end_req = EndGameRequest.model_validate(req.get_json())
        else:
            end_req = EndGameRequest()
    except (ValueError, ValidationError) as exc:
        return json_error("invalid_req", str(exc), 422)

    try:
        room_doc = room_repo.get_room(session_code)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage unavailable", 503)

    if room_doc is None:
        return json_error("not_found", f"Room {session_code} not found.", 404)

    auth = authenticate_player(req, room_doc)
    if isinstance(auth, func.HttpResponse):
        return auth

    player_id, _ = auth
    game_state = room_doc_to_game_state(room_doc)
    if player_id != game_state.host_id:
        return json_error("forbidden", "Only the host can end the game.", 403)
    if game_state.phase in (GamePhase.LOBBY, GamePhase.FINISHED):
        return json_error("conflict", "Game can only be ended while in progress.", 409)
    if end_req.expected_state_version is not None and game_state.state_version != end_req.expected_state_version:
        return json_error("conflict", "State was not as expected.", 409)

    end_game(game_state, player_id)
    updated_room_doc = apply_game_state_to_room_doc(room_doc, game_state)

    try:
        room_repo.save_room(updated_room_doc)
    except StaleRoomError:
        return json_error("conflict", "Room state is stale.", 409)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage unavailable", 503)

    emit_signalr_messages(signalr_out, [build_state_changed_message(game_state, "game_ended")])
    return func.HttpResponse(
        build_session_state(updated_room_doc, game_state).model_dump_json(),
        status_code=200,
        mimetype="application/json",
    )


def execute_advance_round(req, session_code, signalr_out, room_repo, chain_repo):
    raw_body = req.get_body()
    try:
        if raw_body and raw_body.strip():
            advance_request = AdvanceRoundRequest.model_validate(req.get_json())
        else:
            return json_error("invalid_req", "Missing expected_state_version.", 422)
    except (ValueError, ValidationError) as exc:
        return json_error("invalid_req", str(exc), 422)

    try:
        room_doc = room_repo.get_room(session_code)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage unavailable", 503)

    if room_doc is None:
        return json_error("not_found", f"Room {session_code} not found.", 404)

    auth = authenticate_player(req, room_doc)
    if isinstance(auth, func.HttpResponse):
        return auth

    game_state = room_doc_to_game_state(room_doc)
    player_id, _ = auth

    if player_id != game_state.host_id:
        return json_error("forbidden", "Round can only be advanced by the host.", 403)
    if game_state.phase in (GamePhase.LOBBY, GamePhase.FINISHED):
        return json_error("conflict", "Game cannot be advanced from this phase.", 409)
    if game_state.state_version != advance_request.expected_state_version:
        return json_error("conflict", "Not the expected state version.", 409)
    if game_state.phase == GamePhase.COMPOSING and advance_request.expected_round is not None and game_state.current_round != advance_request.expected_round:
        return json_error("conflict", "Not the expected round number.", 409)

    try:
        for attempt in range(5):
            room_doc = room_repo.get_room(session_code)
            if room_doc is None:
                return json_error("not_found", f"Room {session_code} not found.", 404)
            game = room_doc_to_game_state(room_doc)
            if game.state_version != advance_request.expected_state_version:
                return json_error("conflict", "Not the expected state version.", 409)
            if game.phase in (GamePhase.LOBBY, GamePhase.FINISHED):
                return json_error("conflict", "Game cannot be advanced from this phase.", 409)

            events = []
            resume_game(game, datetime.now(timezone.utc))
            if game.phase == GamePhase.PROMPT_SUBMISSION:
                events = _reconcile_prompts(game, chain_repo, expired=True)
            elif game.phase in (GamePhase.COMPOSING, GamePhase.TRANSITIONING):
                events = _reconcile_patterns(game, room_doc, chain_repo, expired=True)
            elif game.phase in ENDGAME_PHASES:
                if progress_ending(game, datetime.now(timezone.utc), host_advance=True):
                    events = [build_state_changed_message(game, "ending_stage_changed")]

            updated = apply_game_state_to_room_doc(room_doc, game)
            try:
                room_repo.save_room(updated)
            except StaleRoomError:
                if attempt == 4:
                    raise
                continue
            emit_signalr_messages(signalr_out, events)
            return func.HttpResponse(
                build_session_state(updated, game).model_dump_json(),
                status_code=200,
                mimetype="application/json",
            )
    except (ConflictError, ValueError) as exc:
        return json_error("conflict", str(exc), 409)
    except NotFoundError as exc:
        return json_error("not_found", str(exc), 404)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage unavailable.", 503)


def execute_pause(
    req: func.HttpRequest,
    session_code: str,
    signalr_out: func.Out[str],
    room_repo: RoomRepository,
    chain_repo: ChainRepository,
) -> func.HttpResponse:
    """Host only: hold or continue the timer of the current stage. Repeating a request is safe."""
    try:
        paused = PauseRequest.model_validate(req.get_json()).paused
    except (ValueError, ValidationError):
        return json_error("invalid_req", "Say whether the timer is paused.", 422)
    try:
        for attempt in range(5):
            room_doc = room_repo.get_room(session_code)
            if room_doc is None:
                return json_error("not_found", f"Room {session_code} not found.", 404)
            auth = authenticate_player(req, room_doc)
            if isinstance(auth, func.HttpResponse):
                return auth
            game = room_doc_to_game_state(room_doc)
            if auth[0] != game.host_id:
                return json_error("forbidden", "Only the host can pause the timer.", 403)
            now = datetime.now(timezone.utc)
            events = []
            if pause_game(game, now) if paused else resume_game(game, now):
                room_doc = apply_game_state_to_room_doc(room_doc, game)
                try:
                    room_repo.save_room(room_doc)
                except StaleRoomError:
                    if attempt == 4:
                        raise
                    continue
                events = [build_state_changed_message(game, "game_paused" if paused else "game_resumed")]
            state = build_session_state(room_doc, game)
            if events and not paused:
                # Everyone may have finished during the pause.
                state, more = reconcile_room(session_code, room_repo, chain_repo)
                events += more
            emit_signalr_messages(signalr_out, events)
            return func.HttpResponse(state.model_dump_json(), status_code=200, mimetype="application/json")
    except NotFoundError as exc:
        return json_error("not_found", str(exc), 404)
    except (ConflictError, ValueError) as exc:
        return json_error("conflict", str(exc), 409)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage unavailable.", 503)


def execute_submit_prompt(
    req: func.HttpRequest,
    session_code: str,
    signalr_out: func.Out[str],
    room_repo: RoomRepository,
    chain_repo: ChainRepository,
) -> func.HttpResponse:
    try:
        room_doc = room_repo.get_room(session_code)
        if room_doc is None:
            return json_error("not_found", "Room not found.", 404)
        auth = authenticate_player(req, room_doc)
        if isinstance(auth, func.HttpResponse):
            return auth
        player_id, _ = auth
        game = room_doc_to_game_state(room_doc)
        if player_id not in game.player_order:
            return json_error("forbidden", "Player is not part of the active game roster.", 403)
        if game.game_mode == GameMode.ai_secret.value:
            return json_error("conflict", "Prompts are AI-generated in secret challenge mode.", 409)

        try:
            prompt = validate_prompt(SubmitPromptRequest.model_validate(req.get_json(), strict=True).prompt)
        except (ValueError, ValidationError):
            return json_error("unprocessable_content", "Prompt must contain 1-500 valid characters.", 422)

        chain_id = game.prompt_chain_ids.get(player_id) or _prompt_chain_id(game, player_id)
        chain = chain_repo.get_chain(session_code, chain_id)
        if chain is None:
            if game.phase != GamePhase.PROMPT_SUBMISSION:
                return json_error("conflict", "Prompts can only be submitted during prompt_submission.", 409)
            if deadline_expired(game, datetime.now(timezone.utc)):
                return json_error("conflict", "Prompt deadline has passed.", 409)

            # Admission inference happens once, outside all persistence/recovery
            # retries, and without holding a database or process lock.
            identity = (game.game_number, tuple(game.player_order))
            try:
                decision = moderate_prompt(prompt)
            except AIFilteredError:
                return json_error("prompt_filtered", "The AI provider could not check this prompt. Try rephrasing it.", 422)
            except AIError as error:
                return json_error(f"prompt_check_{error.code}", "Prompt checking is temporarily unavailable. Please try again.", 503)
            if not decision.allowed:
                return json_error("prompt_rejected", decision.explanation, 422)

            # AI may have taken seconds. Never use its old room snapshot to
            # admit a prompt after a deadline, roster change or Play Again.
            room_doc = room_repo.get_room(session_code)
            if room_doc is None:
                return json_error("not_found", "Room not found.", 404)
            auth = authenticate_player(req, room_doc)
            if isinstance(auth, func.HttpResponse):
                return auth
            current_player_id, _ = auth
            game = room_doc_to_game_state(room_doc)
            if (current_player_id != player_id or player_id not in game.player_order
                    or (game.game_number, tuple(game.player_order)) != identity
                    or game.game_mode == GameMode.ai_secret.value):
                return json_error("conflict", "The match changed while the prompt was checked.", 409)
            # Another exact submission or the deadline timer may have created
            # the immutable slot while moderation was running.
            chain = chain_repo.get_chain(session_code, chain_id)
            if chain is None and (game.phase != GamePhase.PROMPT_SUBMISSION
                                  or deadline_expired(game, datetime.now(timezone.utc))):
                return json_error("conflict", "Prompt submission has closed.", 409)
            try:
                if chain is None:
                    chain = create_chain_document(chain_repo, session_code, chain_id, prompt)
            except ConflictError:
                chain = chain_repo.get_chain(session_code, chain_id)
        if chain is None or chain.get("prompt_automatically_generated") or chain.get("original_prompt") != prompt:
            return json_error("conflict", "A prompt has already been recorded for this player.", 409)

        if game.phase != GamePhase.PROMPT_SUBMISSION:
            # An exact retry after starting composing still succeeds.
            return func.HttpResponse(build_session_state(room_doc, game).model_dump_json(), status_code=200, mimetype="application/json")
        state, events = reconcile_room(session_code, room_repo, chain_repo)
        emit_signalr_messages(signalr_out, events)
        return func.HttpResponse(state.model_dump_json(), status_code=200, mimetype="application/json")
    except NotFoundError as exc:
        return json_error("not_found", str(exc), 404)
    except (ConflictError, ValueError) as exc:
        return json_error("conflict", str(exc), 409)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage unavailable.", 503)


def execute_suggest_prompts(
    req: func.HttpRequest,
    session_code: str,
    room_repo: RoomRepository,
    correlation_id: str,
) -> func.HttpResponse:
    """Generate prompt ideas for one player without changing any game state."""
    try:
        request = PromptSuggestionsRequest.model_validate(req.get_json())
    except (ValueError, ValidationError):
        return json_error(
            "invalid_req",
            "Choose a valid mode and prompt type. Guided mode needs 1-200 characters of guidance.",
            422,
        )

    try:
        room_doc = room_repo.get_room(session_code)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage unavailable.", 503)
    if room_doc is None:
        return json_error("not_found", "Room not found.", 404)
    auth = authenticate_player(req, room_doc)
    if isinstance(auth, func.HttpResponse):
        return auth
    player_id, _ = auth
    game = room_doc_to_game_state(room_doc)
    # Only a player who still owes a prompt can use AI quota.
    if (
        game.phase != GamePhase.PROMPT_SUBMISSION
        or player_id in game.prompt_chain_ids
        or deadline_expired(game, datetime.now(timezone.utc))
    ):
        return json_error("conflict", "Prompt ideas are only available before you submit a prompt.", 409)
    if player_id not in game.player_order:
        return json_error("forbidden", "Player is not part of the active game roster.", 403)

    suggestions = suggest_prompts(request, correlation_id=correlation_id)
    return func.HttpResponse(
        suggestions.model_dump_json(), mimetype="application/json", headers={"Cache-Control": "no-store"},
    )
