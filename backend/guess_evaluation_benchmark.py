import argparse
import json
import os
from collections import defaultdict
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path
from statistics import mean
from time import monotonic
from uuid import uuid4

from pydantic import ValidationError

from ai_service import AIError, AIResponseError, get_ai_service
from guess_evaluation import (
    SCORING_VERSION, ScoringThresholds, evaluate_chain_guesses, normalize_text,
)

DATASET_PATH = Path(__file__).parent / "evaluation" / "guess_pairs.json"
CATEGORIES = ("exact_match", "very_close", "related", "weakly_related", "unrelated")
RELEVANCE = dict(zip(CATEGORIES, (4, 3, 2, 1, 0)))


class CountingEmbeddings:
    """Count logical service calls (including failures); no retries or second client."""

    def __init__(self, service=None):
        self.service = service
        self.requests = 0
        self.dimensions = set()

    def embed_text(self, text, *, correlation_id=None):
        if self.service is None:
            self.service = get_ai_service()
        self.requests += 1
        vector = self.service.embed_text(text, correlation_id=correlation_id)
        if isinstance(vector, (list, tuple)):
            self.dimensions.add(len(vector))
        return vector


def load_pairs(path=DATASET_PATH, split="all"):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    pairs = data["pairs"]
    seen = set()
    groups = {}
    for pair in pairs:
        if pair["id"] in seen or pair["expected"] not in CATEGORIES:
            raise ValueError("Dataset IDs must be unique and labels must use known categories.")
        seen.add(pair["id"])
        normalize_text(pair["prompt"])
        normalize_text(pair["guess"])
        group = (pair["prompt"], pair["prompt_type"], pair["split"])
        if pair["prompt_type"] not in {"song", "semantic"} or pair["split"] not in {"development", "held_out"}:
            raise ValueError("Dataset mode or split is invalid.")
        if groups.setdefault(pair["group_id"], group) != group:
            raise ValueError("Each group must have one prompt, mode and split.")
    return [pair for pair in pairs if split == "all" or pair["split"] == split]


def exact_match_baseline(prompt, guess):
    exact = normalize_text(prompt) == normalize_text(guess)
    return {"classification": "exact_match" if exact else "unrelated", "score": 100.0 if exact else 0.0}


def classification_metrics(rows):
    """Evaluate successful pairs only; failures are reported separately."""
    per_category = {}
    for category in CATEGORIES:
        tp = sum(row["expected"] == category and row["classification"] == category for row in rows)
        fp = sum(row["expected"] != category and row["classification"] == category for row in rows)
        fn = sum(row["expected"] == category and row["classification"] != category for row in rows)
        per_category[category] = {
            "precision": tp / (tp + fp) if tp + fp else 0.0,
            "recall": tp / (tp + fn) if tp + fn else 0.0,
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0,
            "support": tp + fn,
        }
    paraphrases = [row for row in rows if row["kind"] == "paraphrase"]
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["group_id"]].append(row)
    concordance = []
    for group in grouped.values():
        for left, right in combinations(group, 2):
            difference = RELEVANCE[left["expected"]] - RELEVANCE[right["expected"]]
            if difference:
                predicted = left["score"] - right["score"]
                concordance.append(0.5 if predicted == 0 else float(difference * predicted > 0))
    return {
        "successful_pairs": len(rows),
        "classification_accuracy": mean(row["expected"] == row["classification"] for row in rows) if rows else None,
        "macro_f1": mean(item["f1"] for item in per_category.values()) if rows else None,
        "per_category": per_category,
        "exact_match_precision": per_category["exact_match"]["precision"] if rows else None,
        "exact_match_recall": per_category["exact_match"]["recall"] if rows else None,
        "paraphrase_close_recall": mean(row["classification"] in {"exact_match", "very_close"} for row in paraphrases) if paraphrases else None,
        "paraphrase_pairs": len(paraphrases),
        "ranking_pairwise_concordance": mean(concordance) if concordance else None,
        "ranking_comparable_pairs": len(concordance),
    }


def run_benchmark(pairs, *, hybrid=False, ai_service=None, thresholds=None):
    grouped = defaultdict(list)
    for pair in pairs:
        grouped[pair["group_id"]].append(pair)
    counter = CountingEmbeddings(ai_service)
    rows, failures, durations = [], [], []
    for group_id, group in grouped.items():
        started = monotonic()
        try:
            if hybrid:
                evaluation = evaluate_chain_guesses(
                    group[0]["prompt"], {pair["id"]: pair["guess"] for pair in group}, counter,
                    prompt_type=group[0]["prompt_type"], thresholds=thresholds, chain_id=group_id,
                )
                predictions = {row.player_id: row.model_dump(mode="json") for row in evaluation.results}
            else:
                predictions = {pair["id"]: exact_match_baseline(pair["prompt"], pair["guess"]) for pair in group}
            rows.extend({
                "id": pair["id"], "group_id": group_id, "expected": pair["expected"], "kind": pair["kind"],
                "classification": predictions[pair["id"]]["classification"], "score": predictions[pair["id"]]["score"],
            } for pair in group)
        except AIError as error:
            failures.append({"group_id": group_id, "code": error.code, "retryable": error.retryable, "excluded_pairs": len(group)})
        finally:
            durations.append((monotonic() - started) * 1000)
    return {
        "method": "hybrid" if hybrid else "normalised_exact_baseline",
        "scoring_version": SCORING_VERSION,
        "thresholds": (thresholds or ScoringThresholds()).model_dump(mode="json") if hybrid else None,
        "attempted_pairs": len(pairs), "attempted_chains": len(grouped),
        "metrics": classification_metrics(rows),
        "embedding_requests": counter.requests, "embedding_dimensions": sorted(counter.dimensions),
        "mean_chain_latency_ms": mean(durations) if durations else None,
        "amortised_pair_latency_ms": sum(durations) / len(pairs) if pairs else None,
        "chain_failure_rate": len(failures) / len(grouped) if grouped else None,
        "excluded_pairs": sum(failure["excluded_pairs"] for failure in failures),
        "failures": failures, "predictions": rows,
    }


def run_smoke(ai_service=None):
    counter = CountingEmbeddings(ai_service)
    prompt = "A mysterious underwater city"
    exact = evaluate_chain_guesses(prompt, {"exact": prompt}, counter)
    exact_requests = counter.requests
    report = evaluate_chain_guesses(prompt, {
        "close": "An enigmatic submerged metropolis",
        "unrelated": "A birthday picnic in a meadow",
        "exact": prompt,
    }, counter, correlation_id=uuid4())
    rows = {row.player_id: row for row in report.results}
    checks = {
        "exact_only_embedding_requests": exact_requests,
        "exact_score": exact.results[0].score,
        "close_above_unrelated": rows["close"].score > rows["unrelated"].score,
        "embedding_dimensions": sorted(counter.dimensions),
        "serialisable": True,
    }
    if exact_requests != 0 or counter.requests != 3 or not counter.dimensions:
        raise AIResponseError("Smoke evaluation did not satisfy embedding reuse checks.")
    result = {"checks": checks, "evaluation": report.model_dump(mode="json")}
    json.dumps(result, allow_nan=False)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("baseline", "smoke", "dataset"))
    parser.add_argument("--live", action="store_true", help="Explicitly permit Azure inference calls.")
    parser.add_argument("--split", choices=("all", "development", "held_out"), default="held_out")
    parser.add_argument("--local-settings", type=Path, help="Opt-in loading of AZURE_OPENAI_* Values only; never printed.")
    parser.add_argument("--output", type=Path)
    defaults = ScoringThresholds()
    parser.add_argument("--very-close", type=float, default=defaults.very_close)
    parser.add_argument("--related", type=float, default=defaults.related)
    parser.add_argument("--weakly-related", type=float, default=defaults.weakly_related)
    args = parser.parse_args(argv)
    if args.mode != "baseline" and not args.live:
        parser.error("smoke/dataset inference requires explicit --live; baseline is credit-free.")
    if args.local_settings and not args.live:
        parser.error("--local-settings is only used for an explicitly enabled live run.")
    try:
        thresholds = ScoringThresholds(very_close=args.very_close, related=args.related, weakly_related=args.weakly_related)
    except ValidationError:
        parser.error("Thresholds must satisfy 0 < weakly_related < related < very_close <= 1.")
    if args.local_settings:
        settings = json.loads(args.local_settings.read_text(encoding="utf-8-sig"))["Values"]
        for key, value in settings.items():
            if key.startswith("AZURE_OPENAI_") and isinstance(value, str):
                os.environ.setdefault(key, value)
    output = {"timestamp_utc": datetime.now(UTC).isoformat(), "mode": args.mode, "live": args.live and args.mode != "baseline"}
    try:
        if args.mode == "smoke":
            output["smoke"] = run_smoke()
        else:
            pairs = load_pairs(split=args.split)
            output["split"] = args.split
            output["baseline"] = run_benchmark(pairs)
            if args.mode == "dataset":
                output["hybrid"] = run_benchmark(pairs, hybrid=True, thresholds=thresholds)
    except AIError as error:
        output["failure"] = {"code": error.code, "retryable": error.retryable}
    text = json.dumps(output, indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    if "failure" in output or output.get("hybrid", {}).get("failures"):
        return 1
    if args.mode == "smoke" and not output["smoke"]["checks"]["close_above_unrelated"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
