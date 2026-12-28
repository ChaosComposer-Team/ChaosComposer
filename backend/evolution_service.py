"""Schedule, store and project the musical evolution of a chain.

saved versions -> comparison -> existing AI queue -> chain document -> shared reveal
See docs/musical-evolution.md.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from ai_job_service import AIJobContext, AIJobService, register_ai_job_handler
from ai_jobs import AIJobRetryableError
from endgame_ai import match_id as build_match_id
from evolution_analysis import (
    FEATURE, ScoreTooLargeError, analyse_chain, fallback_stage, fallback_story, generate_commentary, with_names,
)
from game.ending import ENDGAME_PHASES
from gameplay_service import StaleRoomError, apply_game_state_to_room_doc, room_doc_to_game_state
from musical_evolution import ANALYSIS_VERSION, chain_revision, public_facts
from pattern_store import StaleChainError

logger = logging.getLogger(__name__)

JOB_TYPE_MUSICAL_EVOLUTION = "musical_evolution"
MAX_JOB_ATTEMPTS = 3
# A result counts for a boundary only if it was saved this long before it. The room
# therefore sees one consistent version, even if two players ask at the same moment.
PUBLISH_MARGIN = timedelta(seconds=2)
# After this the screen stops saying that commentary is on its way.
PENDING_LIMIT = timedelta(minutes=5)


# --- Scheduling ----------------------------------------------------------------

def schedule_musical_evolution(
    service: AIJobService, session_code: str, room_repo, chain_repo, *, now: datetime | None = None, room_doc=None,
) -> int:
    """Queue one analysis per chain once composing is over. Safe to call on every request.

    The conditional room write lets one caller claim the work. If that caller stops
    before it has queued a job, players still get the commentary based on measurements.
    """
    now = now or datetime.now(timezone.utc)
    room_doc = room_doc or room_repo.get_room(session_code)
    if room_doc is None:
        return 0
    game = room_doc_to_game_state(room_doc)
    if game.phase not in ENDGAME_PHASES or not game.endgame.get("chain_order") or game.endgame.get("evolution"):
        return 0
    # Private bookkeeping only: the public state version does not change.
    game.endgame["evolution"] = {"requested_at": now.isoformat()}
    try:
        room_repo.save_room(apply_game_state_to_room_doc(room_doc, game))
    except StaleRoomError:
        return 0  # Another request changed the room. The next one tries again if needed.
    queued = 0
    for chain_id in game.endgame["chain_order"]:
        chain = chain_repo.get_chain(game.id, chain_id)
        if chain is None or not chain.get("versions"):
            continue
        revision = chain_revision(chain)
        service.enqueue_job(
            game.id, JOB_TYPE_MUSICAL_EVOLUTION, build_match_id(game), chain_id,
            {"revision": revision}, now=now, revision=f"{ANALYSIS_VERSION}-{revision}",
        )
        queued += 1
    return queued


# --- Worker --------------------------------------------------------------------

def _player_names(chain: dict, analysis: dict) -> dict[str, str]:
    names = {version["player_id"]: version["player_name"] for version in chain["versions"]}
    return {alias: names.get(player_id, "A player") for player_id, alias in analysis["aliases"].items()}


def _store(chain_repo, room_id: str, chain_id: str, revision: str, record: dict) -> str:
    """Save one result for each chain revision. The first result wins."""
    for attempt in range(5):
        chain = chain_repo.get_chain(room_id, chain_id)
        if chain is None or chain_revision(chain) != revision:
            return "stale"
        existing = chain.get("evolution")
        if existing and existing.get("revision") == revision and existing.get("analysis_version") == ANALYSIS_VERSION:
            return existing["status"]
        chain["evolution"] = {
            "schema_version": 1, "analysis_version": ANALYSIS_VERSION, "revision": revision,
            "completed_at": datetime.now(timezone.utc).isoformat(), **record,
        }
        try:
            chain_repo.save_chain(chain)
            return record["status"]
        except StaleChainError:
            if attempt == 4:
                raise AIJobRetryableError("The chain document is busy.") from None
    return "stale"


def _fallback_record(reason: str, correlation_id: str | None) -> dict:
    from ai_service import record_ai_fallback

    record_ai_fallback(FEATURE, reason, correlation_id)
    return {"status": "fallback", "stages": {}, "story": None}


def handle_musical_evolution(ctx: AIJobContext) -> dict[str, Any]:
    """Queue handler. Returns a summary without any musical or player content."""
    from ai_service import AIError, AIUnavailableError, get_ai_service

    room_doc = ctx.room_repo.get_room(ctx.room_id)
    chain = ctx.chain_repo.get_chain(ctx.room_id, ctx.chain_id)
    revision = ctx.payload.get("revision")
    if (
        room_doc is None or chain is None or chain_revision(chain) != revision
        or build_match_id(room_doc_to_game_state(room_doc)) != ctx.match_id
    ):
        return {"status": "stale", "calls": 0}
    existing = chain.get("evolution")
    if existing and existing.get("revision") == revision and existing.get("analysis_version") == ANALYSIS_VERSION:
        return {"status": existing["status"], "calls": 0}

    analysis = analyse_chain(chain)
    automatic = {version["version_id"] for version in chain["versions"] if version.get("automatically_generated")}
    calls = 0
    try:
        result = generate_commentary(
            analysis, chain["original_prompt"], ctx.ai_service or get_ai_service(),
            automatic=automatic, correlation_id=ctx.correlation_id,
        )
    except ScoreTooLargeError:
        record = _fallback_record("score_too_large", ctx.correlation_id)
    except AIUnavailableError as exc:
        if ctx.attempt < MAX_JOB_ATTEMPTS:
            raise  # The existing queue retries it.
        record = _fallback_record(exc.code, ctx.correlation_id)
    except AIError as exc:
        record = _fallback_record(exc.code, ctx.correlation_id)
    else:
        calls = result.calls
        missing = len(result.stages) < len(analysis["versions"]) or result.story is None
        if not result.stages and result.story is None:
            record = _fallback_record("invalid_output", ctx.correlation_id)
        else:
            if missing:
                from ai_service import record_ai_fallback
                record_ai_fallback(FEATURE, "partial_output", ctx.correlation_id)
            names = _player_names(chain, analysis)
            record = {
                "status": "ready",
                "stages": {str(number): with_names(stage, names) for number, stage in result.stages.items()},
                "story": with_names(result.story, names) if result.story else None,
            }
    return {"status": _store(ctx.chain_repo, ctx.room_id, ctx.chain_id, revision, record), "calls": calls}


def handle_evolution_failure(ctx: AIJobContext) -> None:
    """Runs when the queue gives up, so that the state never stays pending."""
    revision = ctx.payload.get("revision")
    if revision:
        _store(ctx.chain_repo, ctx.room_id, ctx.chain_id, revision, _fallback_record("job_failed", ctx.correlation_id))


register_ai_job_handler(JOB_TYPE_MUSICAL_EVOLUTION, handle_musical_evolution, on_failure=handle_evolution_failure)


# --- Projection ------------------------------------------------------------------

def _published(record: dict | None, boundary: datetime | None) -> dict | None:
    """The stored AI result, if it was ready in time. `None` as boundary means any time."""
    if not record or record.get("status") != "ready" or record.get("analysis_version") != ANALYSIS_VERSION:
        return None
    if boundary is not None and datetime.fromisoformat(record["completed_at"]) + PUBLISH_MARGIN > boundary:
        return None
    return record


def evolution_status(chain: dict, endgame: dict, now: datetime) -> str:
    record = chain.get("evolution")
    if record:
        return "ready" if record.get("status") == "ready" else "fallback"
    requested = (endgame.get("evolution") or {}).get("requested_at")
    if requested and now - datetime.fromisoformat(requested) < PENDING_LIMIT:
        return "pending"
    return "fallback"


def project_versions(chain: dict, *, released: int, boundary_for=None) -> tuple[list[dict], dict]:
    """Versions 1..released with their facts and commentary, and the full internal analysis.

    `boundary_for(number)` returns the shared start time of a version's stage.
    """
    analysis = analyse_chain(chain)
    names = _player_names(chain, analysis)
    versions = sorted(chain["versions"], key=lambda version: version["round"])
    projected = []
    for version, entry in list(zip(versions, analysis["versions"]))[:released]:
        automatic = bool(version.get("automatically_generated"))
        record = _published(chain.get("evolution"), boundary_for(entry["number"]) if boundary_for else None)
        text = (record or {}).get("stages", {}).get(str(entry["number"]))
        source = "ai" if text else "measured"
        text = text or with_names(fallback_stage(entry, automatic=automatic), names)
        projected.append({
            **{key: version[key] for key in ("version_id", "round", "player_id", "player_name", "pattern")},
            "automatically_generated": automatic,
            "evolution": {
                **public_facts(entry), "summary": text["summary"], "commentary": text["commentary"], "musical_change": text["musical_change"], "source": source,
            },
        })
    return projected, analysis


def project_story(chain: dict, analysis: dict, *, boundary: datetime | None = None) -> dict:
    record = _published(chain.get("evolution"), boundary)
    story = (record or {}).get("story")
    source = "ai" if story else "measured"
    story = story or with_names(fallback_story(analysis, seed=chain["id"]), _player_names(chain, analysis))
    overall = analysis["overall"]
    return {
        **{key: story.get(key) for key in (
            "tagline", "turning_point_version", "turning_point", "survivor", "feel", "prompt_reflection",
        )},
        "source": source,
        # Measured, never generated: which version each part of the final loop dates back to.
        "origins": [
            {"instrument": instrument, "pitch": pitch, "start": start, "version": number}
            for (instrument, pitch, start), number in overall["origins"].items()
        ],
        "survivors": overall["survivors"],
    }


def project_reveal(chain: dict, reveal: dict, index: int) -> dict:
    """Shared schedule and contributors. Music and commentary are released separately."""
    versions = {number: version for number, version in enumerate(sorted(chain["versions"], key=lambda item: item["round"]), 1)}
    stages = []
    for position, stage in enumerate(reveal["stages"]):
        version = versions.get(stage["version"], {})
        stages.append({
            "index": position, **{key: stage[key] for key in ("kind", "version", "start_at", "play_at", "end_at")},
            "round": version.get("round"), "player_id": version.get("player_id"), "player_name": version.get("player_name"),
        })
    return {"revision": reveal["revision"], "stage_index": index, "stages": stages}
