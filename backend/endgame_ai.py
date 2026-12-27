from fractions import Fraction
from typing import Literal

from pydantic import model_validator

from game.ending import guessers
from game.state import GamePhase, GameState
from guess_evaluation import (
    ChainEvaluation, EmbeddingService, EvaluationModel, GuessEvaluationInputError,
    evaluate_chain_guesses, rank_guesses,
)

AIStatus = Literal["not_requested", "pending", "processing", "completed", "failed", "unavailable"]


class ChainAIRecord(EvaluationModel):
    """Feature result view, not a queue-message or job-storage contract."""

    match_id: str
    chain_id: str
    status: AIStatus
    evaluation: ChainEvaluation | None = None

    @model_validator(mode="after")
    def completed_result(self):
        if (self.status == "completed") != (self.evaluation is not None):
            raise ValueError("Only completed evaluations may contain results.")
        return self


def match_id(game: GameState) -> str:
    """Existing room/game_number boundary; no new game-state identity model."""
    return f"{game.id}:g{game.game_number}"


def eligible_submissions(game: GameState, chain_id: str) -> dict[str, str]:
    submitted = game.endgame["tracks"][chain_id]["guesses"]
    return {pid: submitted[pid] for pid in guessers(game, chain_id) if pid in submitted}


def _stage_allows(game: GameState, chain_id: str, *, revealed: bool) -> bool:
    order = game.endgame.get("chain_order", [])
    if chain_id not in order or chain_id not in game.chain_ids:
        return False
    if game.phase == GamePhase.FINISHED:
        return True
    index = order.index(chain_id)
    current = game.endgame.get("chain_index", 0)
    if game.phase not in {GamePhase.LISTENING, GamePhase.GUESSING, GamePhase.GUESS_REVEAL,
                          GamePhase.PROMPT_REVEAL, GamePhase.VOTING}:
        return False
    allowed = {GamePhase.PROMPT_REVEAL, GamePhase.VOTING}
    if not revealed:
        allowed.add(GamePhase.GUESS_REVEAL)
    return index < current or (index == current and game.phase in allowed)


def evaluate_closed_chain(
    game: GameState, chain: dict, chain_id: str,
    ai_service: EmbeddingService | None = None, *, correlation_id=None, evaluation_job_id=None,
) -> ChainEvaluation:
   
    if not _stage_allows(game, chain_id, revealed=False):
        raise GuessEvaluationInputError("Guesses for this chain are not closed in the current match.")
    if chain.get("roomId") != game.id or chain.get("id") != chain_id:
        raise GuessEvaluationInputError("The chain does not belong to this room and match.")
    return evaluate_chain_guesses(
        chain.get("original_prompt"), eligible_submissions(game, chain_id), ai_service,
        correlation_id=correlation_id, room_id=game.id, match_id=match_id(game),
        chain_id=chain_id, evaluation_job_id=evaluation_job_id,
    )


def _record(game: GameState, chain_id: str) -> ChainAIRecord:
    def fallback(status):
        return ChainAIRecord(match_id=match_id(game), chain_id=chain_id, status=status)

    records = game.endgame.get("ai_evaluation")
    if records is None:
        return fallback("not_requested")
    if not isinstance(records, dict):
        return fallback("unavailable")
    if chain_id not in records:
        return fallback("not_requested")
    try:
        record = ChainAIRecord.model_validate(records[chain_id])
        if record.match_id != match_id(game) or record.chain_id != chain_id:
            return fallback("unavailable")
        report = record.evaluation
        if report is not None:
            if (report.room_id, report.match_id, report.chain_id) != (game.id, match_id(game), chain_id):
                return fallback("unavailable")
            expected = eligible_submissions(game, chain_id)
            if len(report.results) != len(expected) or {row.player_id: row.guess for row in report.results} != expected:
                return fallback("unavailable")
            # Reject duplicate players and inconsistent ranks/order in stored data.
            if len({row.player_id for row in report.results}) != len(report.results):
                return fallback("unavailable")
            if list(report.results) != rank_guesses(report.results):
                return fallback("unavailable")
        return record
    except (ValueError, TypeError):
        return fallback("unavailable")


def project_chain_evaluation(game: GameState, chain_id: str) -> dict | None:
    """Reveal gate and explicit allowlist; internal job IDs/errors are never public."""
    if not _stage_allows(game, chain_id, revealed=True):
        return None
    record = _record(game, chain_id)
    return {
        "status": record.status,
        "scoring_version": record.evaluation.scoring_version if record.evaluation else None,
        "results": [row.model_dump(mode="json") for row in record.evaluation.results] if record.evaluation else [],
    }


def calculate_master_guesser(game: GameState) -> dict:
    """Authoritative averages; missing guesses disqualify without invented zeros."""
    if game.phase != GamePhase.FINISHED:
        raise ValueError("Master Guesser is only available after the match finishes.")
    records = {cid: _record(game, cid) for cid in game.endgame["chain_order"]}
    rows, means = [], {}
    for pid in game.player_order:
        eligible = [cid for cid in records if pid in guessers(game, cid)]
        submitted = [cid for cid in eligible if pid in eligible_submissions(game, cid)]
        scores = [row.score for cid in eligible for row in (
            records[cid].evaluation.results if records[cid].evaluation else []
        ) if row.player_id == pid]
        average = sum((Fraction(str(score)) for score in scores), Fraction()) / len(scores) if scores else None
        award_eligible = bool(eligible) and len(submitted) == len(eligible)
        if award_eligible and len(scores) == len(eligible):
            means[pid] = average
        rows.append({
            "player_id": pid, "average_similarity": float(average) if average is not None else None,
            "evaluated_guesses": len(scores), "submitted_guesses": len(submitted),
            "eligible_chains": len(eligible), "award_eligible": award_eligible, "rank": None,
        })
    # Only full submission + evaluation coverage receives a rank. Input roster
    # order is retained for equal rational means and unranked rows.
    rows.sort(key=lambda row: (row["player_id"] in means, means.get(row["player_id"], Fraction(-1))), reverse=True)
    previous, rank = None, None
    for index, row in enumerate(rows, 1):
        if row["player_id"] in means:
            average = means[row["player_id"]]
            if average != previous:
                rank = index
            row["rank"] = rank
            previous = average
    required = [records[cid] for cid in records if eligible_submissions(game, cid)]
    statuses = [record.status for record in required]
    if required and all(status == "completed" for status in statuses):
        status = "completed"
    elif any(status in {"pending", "processing"} for status in statuses):
        status = "pending"
    elif any(record.evaluation for record in required):
        status = "partial"
    elif any(status in {"failed", "unavailable"} for status in statuses):
        status = "unavailable"
    else:
        status = "not_requested"
    winners = [row["player_id"] for row in rows if row["rank"] == 1 and row["average_similarity"] > 0] if status == "completed" else []
    return {"status": status, "rankings": rows, "winner_ids": winners}
