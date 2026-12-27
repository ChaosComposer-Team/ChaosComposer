"""Authenticated end-game projections and atomic room-scoped submissions."""
from datetime import datetime, timezone
import json
from typing import Literal
import logging

import azure.functions as func
from pydantic import Field, ValidationError

from models import APIModel, Identifier, PromptText
from game.ending import (
    ENDGAME_PHASES, active_chain_id, favourite_targets, guessers, progress_ending, voting_progress,
)
from game.state import GamePhase
from game.realtime import build_state_changed_message, emit_signalr_messages
from gameplay_service import (
    StaleRoomError, apply_game_state_to_room_doc, authenticate_player,
    build_session_state, room_doc_to_game_state,
)
from pattern_store import ConflictError, CosmosStoreError, NotFoundError, json_error
from endgame_ai import calculate_master_guesser, project_chain_evaluation, match_id

logger = logging.getLogger(__name__)

class EndgameCommand(APIModel):
    chain_id: Identifier
    expected_stage: Literal['listening', 'guessing', 'guess_reveal', 'prompt_reveal', 'voting', 'finished']
    text: PromptText | None = None
    target_player_id: Identifier | None = None
    rating: int | None = Field(default=None, strict=True, ge=1, le=5)


def public_chain(game, chain_repo, cid, *, reveal=False, show_known_prompt=False):
    chain = chain_repo.get_chain(game.id, cid)
    if chain is None or not chain.get("versions"):
        raise NotFoundError("Completed musical chain is unavailable.")
    versions = sorted(chain["versions"], key=lambda value: value["round"])
    result = {"chain_id": cid, "pattern": versions[-1]["pattern"]}
    if show_known_prompt:
        result["known_prompt"] = chain["original_prompt"]
    if reveal:
        owner = next((pid for pid, chain_id in game.prompt_chain_ids.items() if chain_id == cid), None)
        result.update({
            "original_prompt": chain["original_prompt"], "prompt_creator_id": owner,
            "prompt_automatically_generated": bool(chain.get("prompt_automatically_generated")),
            "versions": [{key: version[key] for key in (
                "version_id", "round", "player_id", "player_name", "pattern"
            )} | {"automatically_generated": bool(version.get("automatically_generated"))} for version in versions],
        })
    return result


def project_ending(room_doc, game, chain_repo, player_id):
    """Explicit allowlist: never serialize private room/endgame documents."""
    ended_early = bool(game.endgame.get("ended_early"))
    abandon_reason = game.endgame.get("abandon_reason")
    result = {"room": build_session_state(room_doc, game).model_dump(mode="json"),
              "stage": game.phase.value, "chain_index": int(game.endgame.get("chain_index", 0)),
              "chain_count": len(game.endgame.get("chain_order", [])),
              "match_id": match_id(game),
              "ai_evaluation": None,
              "ended_early": ended_early,
              "abandon_reason": abandon_reason}
    if game.phase == GamePhase.FINISHED:
        result["results"] = {
            **game.endgame.get("results", {"best_tracks": [], "fan_favourites": []}),
            "ai_evaluation": None if ended_early and not game.endgame.get("chain_order") else calculate_master_guesser(game),
        }
        chains = []
        for cid in game.endgame.get("chain_order", []):
            try:
                chains.append(public_chain(game, chain_repo, cid, reveal=True))
            except NotFoundError:
                if not ended_early:
                    raise
        result["chains"] = chains
        return result
    cid = active_chain_id(game)
    track = game.endgame["tracks"][cid]
    eligible_guessers = guessers(game, cid)
    can_guess = player_id in eligible_guessers
    result.update({
        "chain": public_chain(
            game, chain_repo, cid,
            reveal=game.phase in {GamePhase.PROMPT_REVEAL, GamePhase.VOTING},
            show_known_prompt=game.phase == GamePhase.GUESSING and player_id in game.player_order and not can_guess,
        ),
        "can_guess": can_guess,
        "my_guess": track["guesses"].get(player_id),
        "my_favourite": track["favourites"].get(player_id),
        "my_rating": track["ratings"].get(player_id),
        "guess_progress": {"submitted": len(track["guesses"]), "eligible": len(eligible_guessers)},
        "voting_progress": voting_progress(game, cid),
        "playback_started_at": track.get("playback_started_at"),
        "ai_evaluation": project_chain_evaluation(game, cid),
    })
    if game.phase in {GamePhase.GUESS_REVEAL, GamePhase.PROMPT_REVEAL, GamePhase.VOTING}:
        result["guesses"] = [{"player_id": pid, "text": track["guesses"][pid]} for pid in game.player_order if pid in track["guesses"]]
    if game.phase == GamePhase.VOTING:
        result["favourite_targets"] = favourite_targets(game, cid, player_id)
    return result


def execute_endgame(req, session_code, signalr_out, room_repo, chain_repo, action=None, *, now=None, ai_job_service=None):
    received_at = datetime.now(timezone.utc)
    now = now or datetime.now(timezone.utc)
    command = None
    if action is not None:
        if action not in {"guess", "favourite", "rating", "advance", "play"}:
            return json_error("not_found", "End-game action not found.", 404)
        try:
            command = EndgameCommand.model_validate(req.get_json())
            supplied = {key for key in ("text", "target_player_id", "rating") if getattr(command, key) is not None}
            required = {"guess": {"text"}, "favourite": {"target_player_id"}, "rating": {"rating"}}.get(action, set())
            if supplied != required:
                raise ValueError("Provide only the fields required for this action.")
        except (ValueError, ValidationError):
            return json_error("invalid_request", "Invalid end-game submission. Guesses need 1–500 characters; ratings need an integer from 1 to 5.", 422)
    try:
        for attempt in range(8):
            room_doc = room_repo.get_room(session_code)
            if room_doc is None:
                return json_error("not_found", "Room not found.", 404)
            auth = authenticate_player(req, room_doc)
            if isinstance(auth, func.HttpResponse):
                return auth
            player_id, _ = auth
            game = room_doc_to_game_state(room_doc)
            if game.phase not in ENDGAME_PHASES | {GamePhase.FINISHED} or (not game.endgame and game.phase != GamePhase.FINISHED):
                return json_error("conflict", "The musical ending has not started.", 409)
            if game.endgame.get("ended_early") and game.phase == GamePhase.FINISHED and action is not None:
                return json_error("conflict", "The game has ended.", 409)
            if player_id not in game.player_order:
                return json_error("forbidden", "Player is not in the frozen game roster.", 403)
            previous_version = game.state_version
            # A deadline wins against a new late contribution. Exact accepted retries still succeed.
            progress_ending(game, now)
            if command:
                if command.chain_id not in game.endgame["tracks"]:
                    return json_error("conflict", "Unknown chain in this room.", 409)
                if action in {"advance", "play"} and player_id != game.host_id:
                    return json_error("forbidden", "Only the host controls shared listening.", 403)
                track = game.endgame["tracks"][command.chain_id]
                category = {"guess": "guesses", "favourite": "favourites", "rating": "ratings"}.get(action)
                value = {"guess": command.text, "favourite": command.target_player_id, "rating": command.rating}.get(action)
                if category and player_id in track[category]:
                    if track[category][player_id] != value:
                        return json_error("conflict", "This submission is already recorded; it cannot be changed.", 409)
                elif category:
                    expected = GamePhase.GUESSING if action == "guess" else GamePhase.VOTING
                    if game.phase != expected or command.expected_stage != expected.value or command.chain_id != active_chain_id(game):
                        return json_error("conflict", "This stage is no longer accepting that submission.", 409)
                    if action == "guess" and player_id not in guessers(game, command.chain_id):
                        return json_error("forbidden", "You already knew this prompt. Enjoy the reveal and voting.", 403)
                    if action == "favourite" and value not in favourite_targets(game, command.chain_id, player_id):
                        return json_error("invalid_target", "Choose another player's submitted guess in this chain.", 422)
                    track[category][player_id] = value
                    game.state_version += 1
                    progress_ending(game, now)
                elif command.expected_stage == game.phase.value and command.chain_id == active_chain_id(game):
                    if game.phase != GamePhase.LISTENING:
                        return json_error("conflict", "Only listening can be controlled by the host. Other stages use server completion rules.", 409)
                    if action == "advance":
                        progress_ending(game, now, host_advance=True)
                    elif not track.get("playback_started_at"):
                        track["playback_started_at"] = now.isoformat()
                        game.state_version += 1
                # Stale host commands return authoritative state, without advancing again.
            if game.state_version != previous_version:
                updated = apply_game_state_to_room_doc(room_doc, game)
                try:
                    room_repo.save_room(updated)
                except StaleRoomError:
                    if attempt == 7:
                        raise
                    continue
                room_doc = updated
                emit_signalr_messages(signalr_out, [build_state_changed_message(game, "ending_updated")])

            if ai_job_service is not None:
                 try:
                     scheduled = ai_job_service.schedule_closed_chain_evaluations(
                         session_code, room_repo, now=now, signalr_out=signalr_out
                     )
                     if scheduled:
                         refreshed = room_repo.get_room(session_code)
                         if refreshed is not None:
                             room_doc = refreshed
                             game = room_doc_to_game_state(room_doc)
                 except Exception as exc:
                     logger.warning("AI evaluation scheduling deferred (%s).", type(exc).__name__)
                     
            payload = project_ending(room_doc, game, chain_repo, player_id)
            payload.update(server_received_at=received_at.isoformat(), server_time=datetime.now(timezone.utc).isoformat())
            return func.HttpResponse(json.dumps(payload), mimetype="application/json", headers={"Cache-Control": "no-store"})
    except NotFoundError as exc:
        return json_error("not_found", str(exc), 404)
    except ConflictError:
        return json_error("conflict", "The room changed. Retry the same submission.", 409)
    except CosmosStoreError:
        return json_error("storage_unavailable", "Game storage is unavailable. Retry the same submission.", 503)
