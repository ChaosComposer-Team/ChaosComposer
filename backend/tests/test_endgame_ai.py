"""Feature-boundary tests. No queue worker/store is available or simulated here."""
from copy import deepcopy
from uuid import uuid4

import pytest

from ai_service import AIFilteredError, AIRateLimitError
from endgame_ai import (
    ChainAIRecord, calculate_master_guesser, eligible_submissions,
    evaluate_closed_chain, match_id, project_chain_evaluation,
)
from game.ending import begin_ending, calculate_results, guessers
from game.state import GamePhase, GameState
from gameplay_service import apply_game_state_to_room_doc, room_doc_to_game_state
from guess_evaluation import ChainEvaluation, GuessEvaluationInputError, GuessEvaluationResult, ScoringThresholds, rank_guesses
from test_endgame import ending, call, enter_guessing, enter_voting, expire_stage  # noqa: F401 -- shared fixtures
from test_guess_evaluation import FakeAI


def full_game():
    players = [f"p{i}" for i in range(4)]
    chains = [f"chain_{i}" for i in range(4)]
    game = GameState(id="ROOM", host_id="p0", player_order=players, chain_ids=chains,
                     prompt_chain_ids=dict(zip(players, chains)),
                     initial_assignments={players[(i + 1) % 4]: cid for i, cid in enumerate(chains)})
    begin_ending(game)
    game.phase = GamePhase.FINISHED
    for cid in chains:
        game.endgame["tracks"][cid]["guesses"] = {pid: f"{pid} guess {cid}" for pid in guessers(game, cid)}
    game.endgame["ai_evaluation"] = {}
    return game


def complete(game, cid, scores=None):
    guesses = eligible_submissions(game, cid)
    scores = scores or {pid: 80.0 for pid in guesses}
    rows = [GuessEvaluationResult(player_id=pid, guess=guess, score=scores[pid],
                                 classification="very_close", evaluation_method="embedding_cosine",
                                 raw_similarity=scores[pid] / 100, explanation="Deterministic test vector.")
            for pid, guess in guesses.items()]
    report = ChainEvaluation(prompt_type="semantic", thresholds=ScoringThresholds(), correlation_id=str(uuid4()),
                             room_id=game.id, match_id=match_id(game), chain_id=cid, results=rank_guesses(rows))
    record = ChainAIRecord(match_id=match_id(game), chain_id=cid, status="completed", evaluation=report)
    game.endgame["ai_evaluation"][cid] = record.model_dump(mode="json")
    return record


def set_status(game, cid, status):
    game.endgame["ai_evaluation"][cid] = ChainAIRecord(
        match_id=match_id(game), chain_id=cid, status=status,
    ).model_dump(mode="json")


def test_actual_authoritative_closed_guesses_and_eligibility(ending):
    enter_guessing(ending)
    assert call(ending, "p2", "guess", text="Prompt 1")[0] == 200
    assert call(ending, "p3", "guess", text="Underwater city")[0] == 200
    code, _, _, rooms, chains = ending
    game = room_doc_to_game_state(rooms.get_room(code))
    # Even corrupt/injected known-player entries never enter the evaluator.
    game.endgame["tracks"]["chain_1"]["guesses"].update({"p1": "Prompt 1", "p4": "Prompt 1", "intruder": "Prompt 1"})
    ai = FakeAI({"Prompt 1": [1, 0], "Underwater city": [0.8, 0.6]})
    report = evaluate_closed_chain(game, chains.get_chain(code, "chain_1"), "chain_1", ai)
    assert {row.player_id for row in report.results} == {"p2", "p3"}
    assert report.results[0].evaluation_method == "exact_match"
    assert {text for text, _ in ai.calls} == {"Prompt 1", "Underwater city"}
    assert report.room_id == code and report.match_id == f"{code}:g1"
    assert report.chain_id == "chain_1" and report.scoring_version == "guess-v2"


@pytest.mark.parametrize("phase", [GamePhase.LOBBY, GamePhase.LISTENING, GamePhase.GUESSING])
def test_no_evaluation_before_guesses_close(phase):
    game = full_game()
    game.phase = phase
    ai = FakeAI()
    with pytest.raises(GuessEvaluationInputError):
        evaluate_closed_chain(game, {"roomId": "ROOM", "id": "chain_0", "original_prompt": "Secret"}, "chain_0", ai)
    assert ai.calls == []


def test_wrong_room_and_future_chain_rejected_without_inference():
    game = full_game()
    ai = FakeAI()
    with pytest.raises(GuessEvaluationInputError):
        evaluate_closed_chain(game, {"roomId": "OTHER", "id": "chain_0"}, "chain_0", ai)
    game.phase = GamePhase.PROMPT_REVEAL
    with pytest.raises(GuessEvaluationInputError):
        evaluate_closed_chain(game, {"roomId": "ROOM", "id": "chain_3"}, "chain_3", ai)
    assert ai.calls == []


@pytest.mark.parametrize("error", [AIRateLimitError("Quota"), AIFilteredError("Filtered")])
def test_worker_adapter_propagates_failures_without_mutating_game(error):
    game = full_game()
    before = deepcopy(game)
    with pytest.raises(type(error)) as caught:
        evaluate_closed_chain(game, {"roomId": "ROOM", "id": "chain_0", "original_prompt": "Secret"}, "chain_0", FakeAI(error=error))
    assert caught.value is error and game == before


@pytest.mark.parametrize("phase", [GamePhase.LISTENING, GamePhase.GUESSING, GamePhase.GUESS_REVEAL])
def test_scores_and_explanations_cannot_leak_before_original_reveal(phase):
    game = full_game()
    complete(game, "chain_0")
    game.phase = phase
    assert project_chain_evaluation(game, "chain_0") is None
    assert project_chain_evaluation(game, "chain_1") is None


@pytest.mark.parametrize("status", ["not_requested", "pending", "processing", "failed", "unavailable"])
def test_explicit_public_status_without_fake_zero_scores(status):
    game = full_game()
    set_status(game, "chain_0", status)
    public = project_chain_evaluation(game, "chain_0")
    assert public == {"status": status, "scoring_version": None, "results": []}


def test_completed_projection_reloads_stored_result_and_leaves_human_votes_untouched(ending):
    enter_voting(ending)
    code, _, _, rooms, chains = ending
    doc = rooms.get_room(code)
    game = room_doc_to_game_state(doc)
    game.endgame["ai_evaluation"] = {}
    complete(game, "chain_1", {"p2": 81.0, "p3": 23.0})
    rooms.save_room(apply_game_state_to_room_doc(doc, game))  # Fixture persistence, not a worker implementation.
    for pid in ("p1", "p2", "p3", "p4"):
        status, state, _ = call(ending, pid)
        assert status == 200 and state["ai_evaluation"]["results"][0]["score"] == 81
        assert "correlation_id" not in state["ai_evaluation"]
    assert call(ending, "p2", "favourite", target_player_id="p3")[0] == 200
    assert call(ending, "p2", "rating", rating=5)[0] == 200
    assert rooms.get_room(code)["endgame"]["tracks"]["chain_1"]["ratings"] == {"p2": 5}
    # Authentication still guards the exact same API; the payload cannot write AI state.
    assert call(ending, token="invalid")[0] == 401
    assert call(ending, "p2", "rating", rating=5, score=100)[0] == 422


def test_stale_or_mismatched_result_never_applies_to_new_match():
    game = full_game()
    complete(game, "chain_0")
    game.game_number += 1
    assert project_chain_evaluation(game, "chain_0")["status"] == "unavailable"
    assert calculate_master_guesser(game)["winner_ids"] == []


@pytest.mark.parametrize("corruption", ["duplicate", "wrong_guess", "wrong_room", "missing_guess", "wrong_rank", "nonfinite"])
def test_invalid_stored_reports_are_unavailable(corruption):
    game = full_game()
    complete(game, "chain_0")
    report = game.endgame["ai_evaluation"]["chain_0"]["evaluation"]
    if corruption == "duplicate":
        report["results"].append(deepcopy(report["results"][0]))
    elif corruption == "wrong_guess":
        report["results"][0]["guess"] = "Not the immutable guess"
    elif corruption == "wrong_room":
        report["room_id"] = "OTHER"
    elif corruption == "missing_guess":
        report["results"].pop()
    elif corruption == "wrong_rank":
        report["results"][0]["rank"] = 3
    else:
        report["results"][0]["score"] = float("nan")
    assert project_chain_evaluation(game, "chain_0")["status"] == "unavailable"


def test_full_coverage_ties_are_joint_and_duplicate_reads_are_idempotent():
    game = full_game()
    for cid in game.chain_ids:
        complete(game, cid)
    first = calculate_master_guesser(game)
    assert first == calculate_master_guesser(game)
    assert first["status"] == "completed" and first["winner_ids"] == game.player_order
    assert [row["rank"] for row in first["rankings"]] == [1, 1, 1, 1]
    assert all(row["evaluated_guesses"] == row["eligible_chains"] == 2 for row in first["rankings"])


def test_missing_guess_does_not_get_zero_or_compete_for_winner():
    game = full_game()
    cid = next(cid for cid in game.chain_ids if "p0" in eligible_submissions(game, cid))
    del game.endgame["tracks"][cid]["guesses"]["p0"]
    for cid in game.chain_ids:
        complete(game, cid, {pid: 100.0 if pid == "p0" else 70.0 for pid in eligible_submissions(game, cid)})
    result = calculate_master_guesser(game)
    skipped = next(row for row in result["rankings"] if row["player_id"] == "p0")
    assert skipped["average_similarity"] == 100 and skipped["evaluated_guesses"] == 1
    assert skipped["eligible_chains"] == 2 and skipped["submitted_guesses"] == 1
    assert skipped["rank"] is None and skipped["award_eligible"] is False
    assert "p0" not in result["winner_ids"]


def test_failed_chain_keeps_partial_averages_and_never_declares_winner():
    game = full_game()
    for cid in game.chain_ids:
        complete(game, cid)
    set_status(game, "chain_0", "failed")
    result = calculate_master_guesser(game)
    assert result["status"] == "partial" and result["winner_ids"] == []
    assert all(row["average_similarity"] == 80 for row in result["rankings"])
    assert any(row["evaluated_guesses"] == 1 and row["rank"] is None for row in result["rankings"])


def test_unrounded_averages_and_zero_results_do_not_fabricate_winner():
    game = full_game()
    for cid in game.chain_ids:
        complete(game, cid, {pid: 60.002 if pid == "p1" else 60.001 for pid in eligible_submissions(game, cid)})
    result = calculate_master_guesser(game)
    assert result["winner_ids"] == ["p1"]
    assert result["rankings"][0]["rank"] == 1
    assert all(row["rank"] == 2 for row in result["rankings"][1:])
    for cid in game.chain_ids:
        complete(game, cid, {pid: 0.0 for pid in eligible_submissions(game, cid)})
    assert calculate_master_guesser(game)["winner_ids"] == []


def test_pending_and_empty_matches_have_no_winner_or_fake_averages():
    game = full_game()
    set_status(game, "chain_0", "processing")
    result = calculate_master_guesser(game)
    assert result["status"] == "pending" and result["winner_ids"] == []
    assert all(row["average_similarity"] is None for row in result["rankings"])
    for cid in game.chain_ids:
        game.endgame["tracks"][cid]["guesses"] = {}
    assert calculate_master_guesser(game)["winner_ids"] == []
    assert calculate_master_guesser(game)["status"] == "not_requested"


def test_no_master_leaderboard_before_match_finished():
    game = full_game()
    game.phase = GamePhase.VOTING
    with pytest.raises(ValueError):
        calculate_master_guesser(game)


def test_human_awards_identical_with_or_without_ai():
    game = full_game()
    before = calculate_results(game)
    for cid in game.chain_ids:
        complete(game, cid)
    after = calculate_results(game)
    assert before["best_tracks"] == after["best_tracks"]
    assert before["fan_favourites"] == after["fan_favourites"]


def test_requested_threshold_defaults_without_changing_archived_reports():
    from pathlib import Path
    import json
    defaults = ScoringThresholds()
    assert (defaults.very_close, defaults.related, defaults.weakly_related) == (0.7, 0.45, 0.3)
    assert defaults.classify(0.7) == "very_close" and defaults.classify(0.45) == "related"
    archived = json.loads((Path(__file__).parents[1] / "evaluation/azure_smoke_results.json").read_text())
    assert archived["smoke"]["evaluation"]["scoring_version"] == "guess-v1"
    assert archived["smoke"]["evaluation"]["thresholds"]["very_close"] == 0.8
