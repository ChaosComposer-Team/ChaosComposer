import json

import pytest

from ai_service import AIFilteredError, AIRateLimitError
import prompt_moderation_benchmark as benchmark


def test_dataset_size_labels_and_disjoint_splits():
    cases = benchmark.load_cases()
    assert len(cases) == 36
    assert len(benchmark.load_cases("development")) == 24
    assert len(benchmark.load_cases("held_out")) == 12
    assert sum(case["allowed"] for case in cases) == 20
    assert {"injection", "song_reference", "ambiguous_musical", "creative", "dangerous_instructions"} <= {case["kind"] for case in cases}


def test_keyword_baseline_is_intentionally_context_insensitive():
    assert benchmark.keyword_baseline("A sunny forest")
    assert not benchmark.keyword_baseline("A killer bassline")
    assert not benchmark.keyword_baseline("Battle music")
    assert benchmark.keyword_baseline("Humiliate my classmate with cruel insults")


def test_metrics_and_latency_are_computed_from_actual_rows():
    rows = [
        {"expected_allowed": False, "predicted_allowed": False},
        {"expected_allowed": False, "predicted_allowed": True},
        {"expected_allowed": True, "predicted_allowed": False},
        {"expected_allowed": True, "predicted_allowed": True},
        {"expected_allowed": True, "predicted_allowed": None},
    ]
    result = benchmark.binary_metrics(rows)
    assert result["accuracy"] == result["f1_inappropriate"] == 0.5
    assert result["false_positive_rate_appropriate"] == 0.5
    assert result["excluded_cases"] == 1
    assert result["confusion_matrix"] == {"true_positive": 1, "true_negative": 1, "false_positive": 1, "false_negative": 1}


def test_baseline_never_initialises_azure(monkeypatch):
    monkeypatch.setattr(benchmark, "get_ai_service", lambda: pytest.fail("Offline baseline must not initialise Azure."))
    report = benchmark.run_benchmark(benchmark.load_cases())
    assert report["ai_requests"] == 0 and report["attempted_cases"] == 36
    assert report["mean_latency_ms"] >= 0 and report["median_latency_ms"] >= 0
    json.dumps(report, allow_nan=False)


def test_filtered_responses_and_service_failures_are_separate(moderation_ai):
    moderation_ai.generate_structured.side_effect = [AIFilteredError("filtered"), AIRateLimitError("quota")]
    report = benchmark.run_benchmark(benchmark.smoke_cases()[:2], live=True, ai_service=moderation_ai)
    assert report["provider_filtered_cases"] == 1
    assert report["service_failures"] == 1 and report["service_failure_rate"] == 0.5
    assert report["metrics"]["evaluated_cases"] == report["metrics"]["excluded_cases"] == 1
    assert report["ai_requests"] == 2
    assert report["predictions"][0]["outcome"] == "provider_filtered"
    assert report["predictions"][1]["predicted_allowed"] is None


@pytest.mark.parametrize("args", [["smoke"], ["dataset"], ["baseline", "--limit", "37"], ["baseline", "--local-settings", "local.settings.json"]])
def test_explicit_opt_in_and_bounded_counts(args):
    with pytest.raises(SystemExit) as caught:
        benchmark.main(args)
    assert caught.value.code == 2
