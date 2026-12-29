import json
import logging
import os
import secrets
from copy import deepcopy
from datetime import datetime, timezone
from uuid import UUID, uuid4
import azure.functions as func
from chat_http import handle_chat_http
from chat_service import RateLimiter
from azure_functions_openapi.decorator import openapi
from azure_functions_openapi.spec import get_openapi_json
from azure_functions_openapi.swagger_ui import render_swagger_ui
from models import (
    ErrorResponse, CreateSessionRequest, JoinSessionRequest, SessionCreated,
    PlayerCredentials, SessionState, LobbySettingsRequest, ReadyRequest, StartGameRequest,
    SubmitPromptRequest, AssignmentResponse, SubmitPatternRequest,
    AdvanceRoundRequest, RevealResponse, PauseRequest, PlayAgainRequest,
    SessionStatus, PromptSuggestionsRequest, PromptSuggestionsResponse,
)
from typing import Any, Literal
from pydantic import BaseModel
from pattern_store import ConflictError, CosmosStoreError, NotFoundError, get_chain_repository, json_error

from ai_prompts import generate_secret_challenges
from cosmos_room_repository import get_room_repository
from room_cleanup import CleanupLimits, cleanup_enabled, cleanup_once
from room_cleanup_repository import get_room_cleanup_repository
from player_http import (
    handle_join_http,
    handle_get_lobby_http,
    handle_ready_http,
    handle_settings_http,
    handle_leave_http,
    handle_kick_http,
)
from room_store import (
    ROOM_CODE_PATTERN,
    handle_create_room_http,
    handle_room_status_http,
    hash_token,
    normalize_room_code,
)

# Per-instance guards against rapid AI endpoint spam. Global cross-instance
# enforcement requires an external store (e.g. Redis, APIM, or Front Door).
_prompt_limiter = RateLimiter(max_events=5, window=30.0)
_suggestion_limiter = RateLimiter(max_events=5, window=30.0)
_starter_limiter = RateLimiter(max_events=10, window=30.0)


def _check_ai_rate_limit(req: func.HttpRequest, session_code: str, limiter: RateLimiter) -> func.HttpResponse | None:
    token = (req.headers.get("X-Player-Token") or "").strip()
    if not token:
        return None
    if not limiter.allow(f"{session_code}:{hash_token(token)}"):
        response = json_error("rate_limited", "Too many requests. Please wait a moment and try again.", 429)
        response.headers["Retry-After"] = str(int(limiter._window))
        return response
    return None
from game.realtime import SIGNALR_HUB_NAME, emit_signalr_messages
from lobby_realtime import (
    realtime_available,
    subscribe_player,
    unsubscribe_player,
    notify_room_changed,
    GameNotifications,
)
from player_service import authenticate_player, LobbyError
from gameplay_service import (
    execute_get_assignment,
    execute_play_again,
    execute_reveal,
    execute_submit_pattern,
    get_room_repository as get_gameplay_room_repository,
    execute_start_game,
    execute_advance_round,
    execute_pause,
    execute_end_game,
    execute_submit_prompt,
    handle_player_left_gameplay,
    execute_suggest_prompts,
    reconcile_room,
)
from endgame_service import EndgameCommand, execute_endgame
from game.ending import ENDGAME_PHASES
from ai_job_service import get_ai_job_service
from evolution_service import schedule_musical_evolution
from ai_job_store import ai_queue_configured
from ai_jobs import DEFAULT_AI_POISON_QUEUE_NAME, DEFAULT_AI_QUEUE_NAME, queue_job_line
from game_usage import current_game, reset_current_game

app = func.FunctionApp()
logger = logging.getLogger(__name__)

PLAYER_TOKEN = [{
    "name": "X-Player-Token", "in": "header", "required": True,
    "description": "Room-scoped player credential returned by create/join. Validate membership and permissions in the handler.",
    "schema": {"type": "string", "minLength": 1},
}]

ROOM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _generate_room_code(length: int = 4) -> str:
    return "".join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(length))


def inline_schema(model):
    """Produce a self-contained schema for responses= status-code maps."""
    root = deepcopy(model.model_json_schema())
    definitions = root.pop("$defs", {})
    def expand(value):
        if isinstance(value, list):
            return [expand(item) for item in value]
        if not isinstance(value, dict):
            return value
        if "$ref" in value and value["$ref"].startswith("#/$defs/"):
            name = value["$ref"].split("/")[-1]
            merged = deepcopy(definitions[name])
            merged.update({k: v for k, v in value.items() if k != "$ref"})
            return expand(merged)
        return {k: expand(v) for k, v in value.items() if k != "mapping"}
    return expand(root)


def documented_responses(model: type[BaseModel], success: int = 200, errors: tuple[int, ...] = ()):
    descriptions = {
        200: "Successful response", 201: "Created", 401: "Missing or invalid player token",
        403: "Caller is not permitted to perform this action", 404: "Room not found",
        409: "State, round, assignment or duplicate-request conflict",
        422: "Invalid request data", 429: "Too many requests",
        503: "Dependency temporarily unavailable",
    }
    result: dict[int | Literal["default"], Any] = {success: {"description": descriptions[success], "content": {
        "application/json": {"schema": inline_schema(model)}}}}
    for status in sorted(set(errors)):
        result[status] = {"description": descriptions[status], "content": {
            "application/json": {"schema": inline_schema(ErrorResponse)}}}
    return result


def not_implemented(name: str) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps({"code": "not_implemented", "detail": name}),
        status_code=501, mimetype="application/json",
    )



def run_player_handler(req: func.HttpRequest, handler) -> func.HttpResponse:
    session_code = normalize_room_code(
        req.route_params.get("session_code", "")
    )

    if not ROOM_CODE_PATTERN.fullmatch(session_code):
        return json_error(
            "not_found",
            "Room not found.",
            404
        )

    try:
        repository = get_room_repository()
        return handler(req, repository, session_code)

    except CosmosStoreError as exc:
        logger.warning(
            "Player room storage unavailable: %s", exc
        )
        return json_error(
            "storage_unavailable",
            "Room storage is unavailable.",
            503,
        )



@app.route(route="health", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary="Check API liveness",
    description="Checks whether the HTTP API is running.",
    route="/api/health", method="get",
    responses={200: {"description": "API is running"}},
    tags=["health"],
)
def health(req: func.HttpRequest) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps({"status": "ok", "service": "ChaosComposer API"}),
        status_code=200,
        mimetype="application/json",
    )


@app.route(route="health/cosmos", methods=["GET"], auth_level=func.AuthLevel.FUNCTION)
def cosmos_readiness(req: func.HttpRequest) -> func.HttpResponse:
    try:
        get_chain_repository().check_ready()
    except CosmosStoreError as exc:
        logger.warning("Cosmos readiness failed: %s", exc)
        return json_error("storage_unavailable", "Game storage is unavailable.", 503)
    return func.HttpResponse(
        json.dumps({"status": "ok", "dependency": "cosmos"}),
        mimetype="application/json",
    )


@app.route(route="health/ai", methods=["POST"], auth_level=func.AuthLevel.ADMIN)
def ai_readiness(req: func.HttpRequest, context: func.Context) -> func.HttpResponse:
    if os.environ.get("AZURE_OPENAI_ENABLE_SMOKE_CHECK") != "1":
        return json_error("not_found", "Not found.", 404)
    if os.environ.get("AZURE_OPENAI_AUTH_MODE") != "managed_identity":
        return json_error("configuration", "The smoke check requires managed identity mode.", 503)
    operation = req.params.get("check")
    if operation not in {"text", "structured", "embedding"}:
        return json_error("invalid_check", "Choose text, structured or embedding.", 400)

    from ai_service import AIError
    from ai_smoke import check_ai_deployment

    try:
        result = check_ai_deployment(operation, context.invocation_id)
    except AIError as exc:
        return json_error(exc.code, "Azure OpenAI smoke check failed. See the Function App logs.", 503)
    return func.HttpResponse(json.dumps(result), mimetype="application/json")


@app.route(route="openapi.json", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def openapi_json(req: func.HttpRequest) -> func.HttpResponse:
    spec = get_openapi_json(
        title="ChaosComposer API",
        description="Multiplayer game API with authenticated, room-scoped gameplay and real-time updates.",
    )
    return func.HttpResponse(spec, mimetype="application/json")


@app.route(route="docs", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def swagger_ui(req: func.HttpRequest) -> func.HttpResponse:
    return render_swagger_ui()


@app.route(route='sessions', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Create a room',
    description='Create a lobby and its host player; return a unique four-character room code and secret player credentials. Trim and validate names. Host readiness starts false.',
    route='/api/sessions', method='post',
    requests=CreateSessionRequest,
    responses=documented_responses(SessionCreated, success=201, errors=(422,)),
    tags=['sessions'],
)
def create_session(req: func.HttpRequest) -> func.HttpResponse:
    return handle_create_room_http(req, get_room_repository)


@app.route(route='sessions/{session_code}/players', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Join a room',
    description='Join only in lobby, with capacity at most six. Issue a new unique player ID and token; display names are not identity. Reject duplicate normalized display names for this proposed MVP.',
    route='/api/sessions/{session_code}/players', method='post',
    requests=JoinSessionRequest,
    responses=documented_responses(PlayerCredentials, success=201, errors=(404, 409, 422)),
    tags=['players'],
)
def join_session(req: func.HttpRequest) -> func.HttpResponse:
    response = run_player_handler(req, handle_join_http)
    if response.status_code == 201 and realtime_available():
        notify_room_changed(normalize_room_code(req.route_params["session_code"]), "player_joined")
    return response


@app.route(route='sessions/{session_code}', methods=['GET'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Get room state',
    description='Return member-visible status, roster, readiness, round and submission progress. Never return player tokens, original prompts or musical histories here.',
    route='/api/sessions/{session_code}', method='get',
    parameters=PLAYER_TOKEN,
    responses=documented_responses(SessionState, success=200, errors=(401, 403, 404)),
    tags=['sessions'],
)
def get_session(req: func.HttpRequest) -> func.HttpResponse:
    response = run_player_handler(req, handle_get_lobby_http)
    if response.status_code != 200:
        return response
    state = SessionState.model_validate_json(response.get_body())
    now = datetime.now(timezone.utc)

    def respond(current):
        # Countdowns use the server clock, not the clock of each player's computer.
        body = current.model_copy(update={"server_time": datetime.now(timezone.utc)}).model_dump_json()
        return func.HttpResponse(body, mimetype="application/json")

    expired = state.paused_at is None and state.round_deadline is not None and state.round_deadline <= now
    if state.status == "transitioning" or (state.status in {"prompt_submission", "composing"} | {p.value for p in ENDGAME_PHASES} and expired):
        try:
            room_repo = get_gameplay_room_repository()
            state, events = reconcile_room(state.session_code, room_repo,
                                           get_chain_repository(), expired_only=True, now=now)
            emit_signalr_messages(GameNotifications(), events)
            if ai_queue_configured() and events:
                try:
                    job_service = get_ai_job_service()
                    job_service.schedule_closed_chain_evaluations(
                        state.session_code, room_repo, now=now, signalr_out=GameNotifications()
                    )
                    schedule_musical_evolution(job_service, state.session_code, room_repo, get_chain_repository(), now=now)
                except Exception as exc:
                    logger.warning("AI evaluation scheduling deferred (%s).", type(exc).__name__)
            return respond(state)
        except (CosmosStoreError, ConflictError, NotFoundError):
            logger.warning("Deadline reconciliation deferred until next timer invocation.")
    return respond(state)


@app.route(route='sessions/{session_code}/endgame', methods=['GET'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Get authoritative, stage-filtered musical ending',
    description='Authenticated frozen roster only. Returns room, stage, active chain, personal submissions and counts. Guesses appear from guess_reveal; prompt/history from prompt_reveal; totals and rankings only when finished. GET also reconciles server deadlines. Cache-Control: no-store.',
    route='/api/sessions/{session_code}/endgame', method='get', parameters=PLAYER_TOKEN,
    responses={200: {'description': 'Stage-filtered EndgameState; see docs/endgame.md'},
               401: {'description': 'Invalid token'}, 409: {'description': 'Ending not started'}},
    tags=['endgame'],
)
def get_endgame(req: func.HttpRequest) -> func.HttpResponse:
    return _run_endgame(req)


@app.route(route='sessions/{session_code}/endgame/{action}', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Submit guess, favourite or rating; control shared listening and the musical reveal',
    description='Actions: guess (text), favourite (target_player_id), rating (integer 1–5), advance (host listening completion), play (host shared start), reveal_next (host; reveal_index is the current reveal stage), reveal_skip (host; go to voting), awards (host; slide and auto of the awards show). Each request includes chain_id and expected_stage. Exact submission retries succeed; changed duplicates conflict. Missing voters expire on server deadlines.',
    route='/api/sessions/{session_code}/endgame/{action}', method='post', parameters=PLAYER_TOKEN,
    requests=EndgameCommand,
    responses={200: {'description': 'Updated stage-filtered EndgameState'},
               401: {'description': 'Invalid token'}, 403: {'description': 'Ineligible player'},
               409: {'description': 'Stale or conflicting submission'}, 422: {'description': 'Invalid input'}},
    tags=['endgame'],
)
def submit_endgame(req: func.HttpRequest) -> func.HttpResponse:
    return _run_endgame(req, req.route_params.get('action'))


def _run_endgame(req, action=None):
    code = normalize_room_code(req.route_params.get('session_code', ''))
    if not ROOM_CODE_PATTERN.fullmatch(code):
        return json_error('not_found', 'Room not found.', 404)
    try:
        return execute_endgame(req, code, GameNotifications(), get_gameplay_room_repository(), get_chain_repository(), action, ai_job_service=get_ai_job_service() if ai_queue_configured() else None)
    except CosmosStoreError:
        return json_error('storage_unavailable', 'Game storage is unavailable.', 503)


@app.route(route='sessions/{session_code}/status', methods=['GET'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Get room status',
    description='Public, lightweight status (phase, player count, capacity). Excludes roster, names, tokens.',
    route='/api/sessions/{session_code}/status', method='get',
    responses=documented_responses(SessionStatus, success=200, errors=(404,)),
    tags=['sessions'],
)
def get_session_status(req: func.HttpRequest) -> func.HttpResponse:
    return handle_room_status_http(get_room_repository, req.route_params.get("session_code", ""))


@app.route(route='sessions/{session_code}/players/me/ready', methods=['PUT'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Set my lobby readiness',
    description='Idempotently set the authenticated player readiness. Lobby only. No client-supplied player identity.',
    route='/api/sessions/{session_code}/players/me/ready', method='put',
    parameters=PLAYER_TOKEN,
    requests=ReadyRequest,
    responses=documented_responses(SessionState, success=200, errors=(401, 403, 404, 409, 422, 503)),
    tags=['players'],
)
def set_ready(req: func.HttpRequest) -> func.HttpResponse:
    response = run_player_handler(req, handle_ready_http)
    if response.status_code == 200 and realtime_available():
        state = json.loads(response.get_body())
        notify_room_changed(state["session_code"], "readiness_changed", state["state_version"])
    return response


@app.route(route='sessions/{session_code}/settings', methods=['PUT'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Change the game settings (host only)',
    description='Turn AI prompt matching on or off for the next game. Lobby only: the setting is locked once the game starts. Every player sees it in the room state.',
    route='/api/sessions/{session_code}/settings', method='put',
    parameters=PLAYER_TOKEN,
    requests=LobbySettingsRequest,
    responses=documented_responses(SessionState, success=200, errors=(401, 403, 404, 409, 422, 503)),
    tags=['players'],
)
def change_settings(req: func.HttpRequest) -> func.HttpResponse:
    response = run_player_handler(req, handle_settings_http)
    if response.status_code == 200 and realtime_available():
        state = json.loads(response.get_body())
        notify_room_changed(state["session_code"], "settings_changed", state["state_version"])
    return response


@app.route(route='sessions/{session_code}/players/me', methods=['DELETE'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Leave the lobby or active game',
    description='Remove the authenticated player while in lobby or an active game. If the host leaves, transfer host to the earliest remaining joiner. If fewer than 3 players remain during an active game, abandon the game.',
    route='/api/sessions/{session_code}/players/me', method='delete',
    parameters=PLAYER_TOKEN,
    responses=documented_responses(SessionState, success=200, errors=(401, 403, 404, 409, 503)),
    tags=['players'],
)
def leave_session(req: func.HttpRequest) -> func.HttpResponse:
    leaving_player_id = None
    code = normalize_room_code(req.route_params.get("session_code", ""))
    if ROOM_CODE_PATTERN.fullmatch(code):
        try:
            stored = get_room_repository().get_room(code)
            if stored is not None:
                leaving_player_id = authenticate_player(
                    stored, req.headers.get("X-Player-Token", "")
                ).player_id
        except (LobbyError, CosmosStoreError):
            pass

    response = run_player_handler(req, handle_leave_http)
    if response.status_code == 200:
        state = json.loads(response.get_body())
        events = []
        if leaving_player_id and state.get("status") not in ("lobby", "finished"):
            try:
                updated_state, events = handle_player_left_gameplay(
                    state["session_code"],
                    leaving_player_id,
                    get_gameplay_room_repository(),
                    get_chain_repository(),
                )
                if updated_state is not None:
                    response = func.HttpResponse(
                        updated_state.model_dump_json(),
                        status_code=200,
                        mimetype="application/json",
                    )
                    state = json.loads(updated_state.model_dump_json())
            except (CosmosStoreError, ConflictError, ValueError):
                pass
        if realtime_available():
            if leaving_player_id:
                unsubscribe_player(state["session_code"], leaving_player_id)
            if events:
                emit_signalr_messages(GameNotifications(), events)
            notify_room_changed(state["session_code"], "player_left", state["state_version"])
    return response


@app.route(route='sessions/{session_code}/players/{player_id}/kick', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
def kick_session_player(req: func.HttpRequest) -> func.HttpResponse:
    response = run_player_handler(req, handle_kick_http)
    if response.status_code == 200 and realtime_available():
        state = json.loads(response.get_body())
        unsubscribe_player(state["session_code"], req.route_params["player_id"])
        notify_room_changed(state["session_code"], "player_kicked", state["state_version"])
    return response


def _correlation_id(context: func.Context | None) -> str:
    """Use the invocation ID to group AI logs, or a new UUID if there is no usable one."""
    try:
        return str(UUID(context.invocation_id))
    except (AttributeError, TypeError, ValueError):
        return str(uuid4())


def get_secret_challenge_generator():
    """Return the P2 hook: a callable (count, theme) -> list of distinct prompts."""
    return generate_secret_challenges


def _previous_generated_prompts(session_code: str) -> list[str]:
    """Best-effort list of prompts already generated in this room, so a new game avoids them."""
    try:
        chains = get_chain_repository().list_chains_for_session(session_code)
    except CosmosStoreError:
        return []
    prompts = [chain["original_prompt"] for chain in chains if chain.get("prompt_automatically_generated")]
    return prompts[-30:]


@app.route(route='sessions/{session_code}/start', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Start the game (host only)',
    description='Require lobby, 3-6 players, all ready, valid relay_circles, and matching expected_state_version. Freeze player order, the composition length (bars) and total_rounds=relay_circles * N; enter prompt_submission with current_round=0. With game_mode=ai_secret, generate one private prompt per chain (AI, or ready-made prompts if AI is unavailable) and enter composing round 1 directly; the response never contains them. Conditional persistence must reject concurrent or stale starts.',
    route='/api/sessions/{session_code}/start', method='post',
    parameters=PLAYER_TOKEN,
    requests=StartGameRequest,
    responses=documented_responses(SessionState, success=200, errors=(401, 403, 404, 409, 422, 503)),
    tags=['game'],
)
def start_session(req: func.HttpRequest, context: func.Context = None) -> func.HttpResponse:
    session_code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(session_code):
        return json_error("not_found", "Room not found.", 404)
    generator = get_secret_challenge_generator()
    if generator is generate_secret_challenges:
        # The hook only passes (count, theme), so bind the request details here.
        def generator(count, theme):
            return generate_secret_challenges(
                count, theme, avoid=_previous_generated_prompts(session_code),
                correlation_id=_correlation_id(context),
            )
    return execute_start_game(
        req=req,
        session_code=session_code,
        signalr_out=GameNotifications(),
        room_repo=get_gameplay_room_repository(),
        chain_repo=get_chain_repository(),
        secret_challenge_generator=generator,
    )


@app.route(route='sessions/{session_code}/play-again', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Reset a finished room to lobby to play again (host only)',
    description='Retain room membership and reset game state back to lobby after a game finishes.',
    route='/api/sessions/{session_code}/play-again', method='post',
    parameters=PLAYER_TOKEN,
    requests=PlayAgainRequest,
    responses=documented_responses(SessionState, success=200, errors=(401, 403, 404, 409, 422, 503)),
    tags=['game'],
)
def play_again(req: func.HttpRequest) -> func.HttpResponse:
    session_code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(session_code):
        return json_error("not_found", "Room not found.", 404)
    return execute_play_again(
        req=req,
        session_code=session_code,
        signalr_out=GameNotifications(),
        room_repo=get_gameplay_room_repository(),
    )


@app.route(route='sessions/{session_code}/prompts', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Submit my starting prompt',
    description='Authenticate and validate one prompt per frozen player, then check new user text through shared Azure AI moderation before storage. Policy/provider-filter rejection returns 422; unavailable checking returns 503 without acceptance. Revalidate match and deadline after checking. Exact accepted retries avoid inference; changed duplicate prompts conflict. Create immutable chains and conditionally enter composing round 1 after every chain persists. Deadline recovery retains labelled fallback prompts. Never expose other original prompts in room state.',
    route='/api/sessions/{session_code}/prompts', method='post',
    parameters=PLAYER_TOKEN,
    requests=SubmitPromptRequest,
    responses=documented_responses(SessionState, success=200, errors=(401, 403, 404, 409, 422, 429, 503)),
    tags=['prompts'],
)
def submit_prompt(req: func.HttpRequest) -> func.HttpResponse:
    session_code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(session_code):
        return json_error("not_found", "Room not found.", 404)
    limited = _check_ai_rate_limit(req, session_code, _prompt_limiter)
    if limited is not None:
        return limited
    return execute_submit_prompt(
        req=req,
        session_code=session_code,
        signalr_out=GameNotifications(),
        room_repo=get_gameplay_room_repository(),
        chain_repo=get_chain_repository(),
    )


@app.route(route='sessions/{session_code}/prompt-suggestions', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Suggest starting prompts',
    description='Return three prompt ideas to a player who still owes a prompt in prompt_submission. Nothing is saved or submitted: the player edits an idea and sends it to /prompts. source=ai for live AI ideas; source=fallback for ready-made ideas when AI is unavailable. Send the ideas just shown in exclude to avoid repeats.',
    route='/api/sessions/{session_code}/prompt-suggestions', method='post',
    parameters=PLAYER_TOKEN,
    requests=PromptSuggestionsRequest,
    responses=documented_responses(PromptSuggestionsResponse, success=200, errors=(401, 403, 404, 409, 422, 429, 503)),
    tags=['prompts'],
)
def suggest_prompts(req: func.HttpRequest, context: func.Context = None) -> func.HttpResponse:
    session_code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(session_code):
        return json_error("not_found", "Room not found.", 404)
    limited = _check_ai_rate_limit(req, session_code, _suggestion_limiter)
    if limited is not None:
        return limited
    return execute_suggest_prompts(
        req=req,
        session_code=session_code,
        room_repo=get_gameplay_room_repository(),
        correlation_id=_correlation_id(context),
    )


@app.route(route='sessions/{session_code}/assignment', methods=['GET'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Get my current chain input',
    description='Composing only. Return kind=prompt and assigned text in round 1; return kind=pattern, previous_version_id and the previous saved pattern in rounds 2..N. Never return original prompts or full history in later rounds. Resolve assignment from authenticated player identity.',
    route='/api/sessions/{session_code}/assignment', method='get',
    parameters=PLAYER_TOKEN,
    responses=documented_responses(AssignmentResponse, success=200, errors=(401, 403, 404, 409, 503)),
    tags=['game'],
)
def get_assignment(req: func.HttpRequest) -> func.HttpResponse:
    session_code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(session_code):
        return json_error("not_found", "Room not found.", 404)
    return execute_get_assignment(
        req=req,
        session_code=session_code,
        room_repo=get_gameplay_room_repository(),
        chain_repo=get_chain_repository(),
    )


@app.route(route='sessions/{session_code}/starter-composition', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
def starter_composition(req: func.HttpRequest) -> func.HttpResponse:
    """Use only the authenticated first-round prompt, never a client-supplied prompt."""
    from ai_service import AIError, get_ai_service
    from starter_composition import generate_starter
    code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(code):
        return json_error("not_found", "Room not found.", 404)
    limited = _check_ai_rate_limit(req, code, _starter_limiter)
    if limited is not None:
        return limited
    assignment_response = execute_get_assignment(req, code, get_gameplay_room_repository(), get_chain_repository())
    if assignment_response.status_code != 200:
        return assignment_response
    assignment = AssignmentResponse.model_validate_json(assignment_response.get_body()).assignment
    if assignment.kind != "prompt":
        return json_error("conflict", "AI starters are only available in the first composing round.", 409)
    try:
        pattern = generate_starter(assignment.prompt, get_ai_service(), assignment.bars)
        return func.HttpResponse(pattern.model_dump_json(), mimetype="application/json",
                                 headers={"Cache-Control": "no-store"})
    except (AIError, ValueError):
        return json_error("starter_unavailable", "Unable to generate a starter. Compose manually or retry.", 503)


@app.route(route='sessions/{session_code}/recordings', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
def record_audio(req: func.HttpRequest) -> func.HttpResponse:
    from recordings import upload_recording
    code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(code):
        return json_error("not_found", "Room not found.", 404)
    return upload_recording(req, code, get_gameplay_room_repository())


@app.route(route='sessions/{session_code}/recordings/{chain_id}/{recording_id}', methods=['GET'], auth_level=func.AuthLevel.ANONYMOUS)
def get_recording(req: func.HttpRequest) -> func.HttpResponse:
    from recordings import download_recording
    code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(code):
        return json_error("not_found", "Room not found.", 404)
    return download_recording(req, code, req.route_params["chain_id"], req.route_params["recording_id"],
                              get_gameplay_room_repository(), get_chain_repository())


@app.route(route='sessions/{session_code}/submissions', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Submit my musical pattern',
    description='Validate token, composing state, expected_round and assigned chain_id. Validate pattern and unique instrument IDs; persist an immutable contribution before counting it accepted. Same submission_id with identical content returns current state without another contribution; conflicting reuse or a second contribution conflicts. Retried accepted submissions remain idempotent after round advancement. After all N contributions persist or the server deadline expires, reconcile durable versions using conditional room updates, rotate assignments, clear submission progress or finish. Missing versions receive labelled automatic replacements.',
    route='/api/sessions/{session_code}/submissions', method='post',
    parameters=PLAYER_TOKEN,
    requests=SubmitPatternRequest,
    responses=documented_responses(SessionState, success=200, errors=(401, 403, 404, 409, 422, 503)),
    tags=['patterns'],
)
def submit_pattern(req: func.HttpRequest) -> func.HttpResponse:
    session_code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(session_code):
        return json_error("not_found", "Room not found.", 404)
    return execute_submit_pattern(
        req=req,
        session_code=session_code,
        signalr_out=GameNotifications(),
        room_repo=get_gameplay_room_repository(),
        chain_repo=get_chain_repository(),
    )


@app.route(route='sessions/{session_code}/end', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
def end_session_game(req: func.HttpRequest) -> func.HttpResponse:
    session_code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(session_code):
        return json_error("not_found", "Room not found.", 404)
    return execute_end_game(
        req=req,
        session_code=session_code,
        signalr_out=GameNotifications(),
        room_repo=get_gameplay_room_repository(),
    )


@app.route(route='sessions/{session_code}/advance', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Advance a completed round (host only)',
    description='Optional host recovery endpoint. Require composing, matching expected_round and expected_state_version, and all contributions persisted or the server deadline expired. The same reconciliation runs automatically on a timer; missing versions receive labelled fallbacks.',
    route='/api/sessions/{session_code}/advance', method='post',
    parameters=PLAYER_TOKEN,
    requests=AdvanceRoundRequest,
    responses=documented_responses(SessionState, success=200, errors=(401, 403, 404, 409, 422, 503)),
    tags=['game'],
)
def advance_round(req: func.HttpRequest) -> func.HttpResponse:
    session_code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(session_code):
        return json_error("not_found", "Room not found.", 404)
    return execute_advance_round(
        req=req,
        session_code=session_code,
        signalr_out=GameNotifications(),
        room_repo=get_gameplay_room_repository(),
        chain_repo=get_chain_repository(),
    )


@app.route(route='sessions/{session_code}/pause', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Pause or resume the timer (host only)',
    description='Holds the countdown of any timed stage, including the shared reveal. Contributions are still accepted. The stage changes only after resuming, or when the host advances the game. Repeating a request is safe.',
    route='/api/sessions/{session_code}/pause', method='post',
    parameters=PLAYER_TOKEN,
    requests=PauseRequest,
    responses=documented_responses(SessionState, success=200, errors=(401, 403, 404, 409, 422, 503)),
    tags=['game'],
)
def pause_session(req: func.HttpRequest) -> func.HttpResponse:
    session_code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(session_code):
        return json_error("not_found", "Room not found.", 404)
    return execute_pause(
        req=req,
        session_code=session_code,
        signalr_out=GameNotifications(),
        room_repo=get_gameplay_room_repository(),
        chain_repo=get_chain_repository(),
    )


@app.route(route='sessions/{session_code}/reveal', methods=['GET'], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary='Reveal completed musical chains',
    description='Finished only, room members only. Return every original prompt and immutable pattern stage in ascending round order, plus final_version_id. No rendered audio mix is required.',
    route='/api/sessions/{session_code}/reveal', method='get',
    parameters=PLAYER_TOKEN,
    responses=documented_responses(RevealResponse, success=200, errors=(401, 403, 404, 409, 503)),
    tags=['game'],
)
def reveal(req: func.HttpRequest) -> func.HttpResponse:
    session_code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(session_code):
        return json_error("not_found", "Room not found.", 404)
    return execute_reveal(
        req=req,
        session_code=session_code,
        room_repo=get_gameplay_room_repository(),
        chain_repo=get_chain_repository(),
    )


get_reveal = reveal

@app.route(route='realtime/status', methods=['GET'], auth_level=func.AuthLevel.ANONYMOUS)
def realtime_status(req: func.HttpRequest) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps({"enabled": realtime_available()}),
        mimetype="application/json",
    )


def _validate_realtime_member(req: func.HttpRequest):
    """Validate room membership before issuing a SignalR credential or subscription."""
    code = normalize_room_code(req.route_params.get("session_code", ""))
    if not ROOM_CODE_PATTERN.fullmatch(code):
        return None, None, json_error("not_found", "Room not found.", 404)
    try:
        stored = get_room_repository().get_room(code)
        if stored is None:
            return None, None, json_error("not_found", "Room not found.", 404)
        member = authenticate_player(stored, req.headers.get("X-Player-Token", ""))
        return code, member, None
    except LobbyError as exc:
        return None, None, json_error("unauthorized", str(exc), exc.status_code)
    except CosmosStoreError:
        return None, None, json_error("storage_unavailable", "Room storage unavailable.", 503)


@app.route(
    route='sessions/{session_code}/realtime/negotiate',
    methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS,
)
@app.generic_input_binding(
    arg_name='connectionInfo', type='signalRConnectionInfo',
    hubName=SIGNALR_HUB_NAME,
    connectionStringSetting='AzureSignalRConnectionString',
    userId='{query.player_id}',
)
@openapi(
    summary="Negotiate an authenticated room connection",
    description="Validate the player token, room membership and requested player_id before returning a SignalR client token.",
    route="/api/sessions/{session_code}/realtime/negotiate", method="post",
    parameters=PLAYER_TOKEN + [{"name": "player_id", "in": "query", "required": True, "schema": {"type": "string"}}],
    responses={200: {"description": "SignalR client URL and accessToken"}, 401: {"description": "Invalid player token"},
               403: {"description": "Player mismatch"}, 404: {"description": "Room not found"}, 503: {"description": "Realtime unavailable"}},
    tags=["realtime"],
)
def lobby_negotiate(req: func.HttpRequest, connectionInfo) -> func.HttpResponse:
    if not realtime_available():
        return json_error('realtime_disabled', 'SignalR is not configured.', 503)
    code, member, error = _validate_realtime_member(req)
    if error is not None:
        return error
    if req.params.get('player_id') != member.player_id:
        return json_error('forbidden', 'Player identity does not match token.', 403)
    info = json.loads(connectionInfo)
    return func.HttpResponse(
        json.dumps({'url': info['url'], 'accessToken': info['accessToken']}),
        mimetype='application/json',
    )


@app.route(route="sessions/{session_code}/chat", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
@openapi(
    summary="Send a room chat message",
    description="Members only. The text is length-limited, rate-limited and moderated, then delivered live to this room only. Messages are not stored.",
    route="/api/sessions/{session_code}/chat", method="post",
    parameters=PLAYER_TOKEN,
    responses={201: {"description": "Message delivered"}, 401: {"description": "Invalid player token"},
               404: {"description": "Room not found"}, 422: {"description": "Empty, too long or blocked message"},
               429: {"description": "Sending too quickly"}, 503: {"description": "Moderation or storage unavailable"}},
    tags=["chat"],
)
def send_chat_message_route(req: func.HttpRequest) -> func.HttpResponse:
    return handle_chat_http(req, get_room_repository(), req.route_params.get("session_code", ""),
                            GameNotifications().set)
@app.route(
    route='sessions/{session_code}/realtime/subscribe',
    methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS,
)
def lobby_subscribe(req: func.HttpRequest) -> func.HttpResponse:
    if not realtime_available():
        return json_error('realtime_disabled', 'SignalR is not configured.', 503)
    code, member, error = _validate_realtime_member(req)
    if error is not None:
        return error
    if not subscribe_player(code, member.player_id):
        return json_error('realtime_unavailable', 'Unable to subscribe to room updates.', 503)
    return func.HttpResponse(
        json.dumps({'subscribed': True}), mimetype='application/json',
    )


@app.timer_trigger(schedule="0 */5 * * * *", arg_name="timer", run_on_startup=False, use_monitor=False)
def cleanup_abandoned_rooms(timer: func.TimerRequest) -> None:
    """Delete abandoned rooms and their chains."""
    if not cleanup_enabled():
        return
    try:
        summary = cleanup_once(get_room_cleanup_repository(), limits=CleanupLimits.from_env())
        logger.info("Room cleanup removed %d room(s) and skipped %d.", summary.deleted, summary.skipped)
    except CosmosStoreError as exc:
        logger.warning("Room cleanup deferred (%s).", type(exc).__name__)


@app.timer_trigger(schedule="*/15 * * * * *", arg_name="timer", run_on_startup=False, use_monitor=False)
def process_expired_games(timer: func.TimerRequest) -> None:
    """Recover expired phases concurrently within the timer budget."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from time import monotonic

    now = datetime.now(timezone.utc)
    deadline = monotonic() + 12.0
    room_repo = get_gameplay_room_repository()
    chain_repo = get_chain_repository()
    queue_active = ai_queue_configured()
    job_service = get_ai_job_service() if queue_active else None

    def handle_room(code: str) -> None:
        if monotonic() >= deadline:
            return
        try:
            _, events = reconcile_room(code, room_repo, chain_repo, expired_only=True, now=now)
            emit_signalr_messages(GameNotifications(), events)
            if job_service is not None and events:
                job_service.schedule_closed_chain_evaluations(
                    code, room_repo, now=now, signalr_out=GameNotifications()
                )
                schedule_musical_evolution(job_service, code, room_repo, chain_repo, now=now)
        except (CosmosStoreError, ConflictError, NotFoundError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Deadline reconciliation deferred (%s).", type(exc).__name__)

    codes = list(room_repo.expired_room_codes(now))
    if codes:
        with ThreadPoolExecutor(max_workers=min(8, len(codes))) as pool:
            futures = [pool.submit(handle_room, code) for code in codes]
            for future in as_completed(futures):
                if monotonic() >= deadline:
                    break
                future.result()
    if job_service is not None and monotonic() < deadline:
        try:
            recovered = job_service.recover_unqueued_jobs(now=now)
            if recovered:
                logger.info("Recovered %d unqueued AI job(s).", recovered)
        except CosmosStoreError as exc:
            logger.warning("AI job outbox recovery deferred (%s).", type(exc).__name__)


@app.queue_trigger(
    arg_name="msg",
    queue_name=DEFAULT_AI_QUEUE_NAME,
    connection="AzureWebJobsStorage",
)
def process_ai_evaluation_job(msg: func.QueueMessage, context: func.Context) -> None:
    """Execute background AI evaluation jobs from Azure Queue Storage."""
    started = datetime.now(timezone.utc)
    outcome = "retry"
    reset_current_game()
    try:
        outcome = get_ai_job_service().process_queue_message(
            msg.get_body(),
            correlation_id=context.invocation_id,
            signalr_out=GameNotifications(),
        )
    finally:
        logger.info(queue_job_line(msg, context.invocation_id, outcome, started, current_game()))


@app.queue_trigger(
    arg_name="msg",
    queue_name=DEFAULT_AI_POISON_QUEUE_NAME,
    connection="AzureWebJobsStorage",
)
def process_ai_evaluation_poison_job(msg: func.QueueMessage, context: func.Context) -> None:
    """Mark exhausted AI jobs unavailable so players never remain stuck on pending."""
    started = datetime.now(timezone.utc)
    reset_current_game()
    outcome = get_ai_job_service().handle_poison_message(
        msg.get_body(),
        signalr_out=GameNotifications(),
    )
    logger.warning(queue_job_line(msg, context.invocation_id, "poisoned", started, current_game()))
    logger.warning("AI evaluation poison message handled (outcome=%s).", outcome)
