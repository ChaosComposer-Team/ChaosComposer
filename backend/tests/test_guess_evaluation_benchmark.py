import json

import pytest

import guess_evaluation_benchmark as benchmark
from ai_service import AIRateLimitError
from test_guess_evaluation import FakeAI


def test_dataset_has_disjoint_prompt_groups_and_all_required_topics():
    pairs = benchmark.load_pairs()
    assert len(pairs) == 40
    development = benchmark.load_pairs(split="development")
    held_out = benchmark.load_pairs(split="held_out")
    assert len(development) == len(held_out) == 20
    assert not {pair["prompt"] for pair in development} & {pair["prompt"] for pair in held_out}
    assert {pair["expected"] for pair in pairs} == set(benchmark.CATEGORIES)
    assert {"creative", "genre", "emotion", "song", "negation"} == {pair["topic"] for pair in pairs}


def test_baseline_and_known_metrics_are_credit_free(monkeypatch):
    monkeypatch.setattr(benchmark, "get_ai_service", lambda: pytest.fail("Baseline must not create an AI service."))
    report = benchmark.run_benchmark(benchmark.load_pairs())
    assert report["embedding_requests"] == 0
    assert report["attempted_pairs"] == 40
    assert report["metrics"]["classification_accuracy"] == pytest.approx(0.45)
    assert report["metrics"]["exact_match_recall"] == 1
    assert report["metrics"]["exact_match_precision"] == 1
    assert report["metrics"]["paraphrase_close_recall"] == 0
    assert report["chain_failure_rate"] == 0
    json.dumps(report, allow_nan=False)


def test_metrics_penalise_tied_rankings_and_cover_all_five_classes():
    rows = [
        {"expected": "very_close", "classification": "unrelated", "score": 0, "kind": "paraphrase", "group_id": "g"},
        {"expected": "unrelated", "classification": "unrelated", "score": 0, "kind": "unrelated", "group_id": "g"},
    ]
    metrics = benchmark.classification_metrics(rows)
    assert metrics["classification_accuracy"] == 0.5
    assert metrics["macro_f1"] == pytest.approx((2 / 3) / 5)
    assert metrics["ranking_pairwise_concordance"] == 0.5
    assert metrics["ranking_comparable_pairs"] == 1
    assert benchmark.classification_metrics([])["classification_accuracy"] is None


def test_failed_chains_are_excluded_and_not_assigned_zero_scores():
    report = benchmark.run_benchmark(benchmark.load_pairs(split="held_out"), hybrid=True,
                                     ai_service=FakeAI(error=AIRateLimitError("Temporary quota failure")))
    # Song group succeeds without AI; all four semantic groups fail atomically.
    assert report["attempted_chains"] == 5
    assert report["chain_failure_rate"] == 0.8
    assert report["excluded_pairs"] == 16
    assert report["metrics"]["successful_pairs"] == 4
    assert report["embedding_requests"] == 4
    assert all(failure["retryable"] for failure in report["failures"])
    assert all(row["group_id"] == "h-song" for row in report["predictions"])


def test_smoke_checks_embedding_reuse_with_fake_vectors():
    ai = FakeAI({
        "A mysterious underwater city": [1, 0],
        "An enigmatic submerged metropolis": [0.9, 0.1],
        "A birthday picnic in a meadow": [0, 1],
    })
    report = benchmark.run_smoke(ai)
    assert report["checks"]["exact_only_embedding_requests"] == 0
    assert report["checks"]["close_above_unrelated"] is True
    assert report["checks"]["embedding_dimensions"] == [2]
    assert len(ai.calls) == 3


@pytest.mark.parametrize("args", [["smoke"], ["dataset"], ["baseline", "--local-settings", "local.settings.json"]])
def test_live_runs_require_explicit_enablement(args):
    with pytest.raises(SystemExit) as caught:
        benchmark.main(args)
    assert caught.value.code == 2
