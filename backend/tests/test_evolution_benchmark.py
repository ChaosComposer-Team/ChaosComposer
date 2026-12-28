"""The whole benchmark with a mocked model: independent facts, coverage and limits."""
import json

import pytest

import evolution_benchmark
from evolution_analysis import analyse_chain, build_request
from evolution_benchmark import build_chain, evaluate_case, fact_errors, load_cases, summarise
from pattern_store import validate_musical_pattern
from models import parse_musical_pattern

CASES = load_cases()


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_measured_facts_match_the_hand_written_expectations(case):
    chain = build_chain(case)
    for version in chain["versions"]:
        validate_musical_pattern(parse_musical_pattern(version["pattern"]))
    analysis = analyse_chain(chain)
    assert fact_errors(case, analysis) == []
    assert set(case["expected"]) == {str(entry["number"]) for entry in analysis["versions"][1:]}


def test_mocked_run_covers_every_stage_and_story():
    rows = [evaluate_case(case) for case in CASES]
    summary = summarise(rows)
    assert 10 <= summary["chains"] <= 15
    assert summary["stages_accepted"] == f"{summary['versions']}/{summary['versions']}", [row["problems_left"] for row in rows]
    assert summary["stories_accepted"] == f"{len(CASES)}/{len(CASES)}", [row["problems_left"] for row in rows]
    assert summary["calls"] == 2 * len(CASES)


def test_subtle_case_is_invisible_in_the_totals_but_not_in_the_request():
    case = next(case for case in CASES if case["id"] == "offbeat-hats")
    analysis = analyse_chain(build_chain(case))
    before, after = (entry["measured"] for entry in analysis["versions"][:2])
    assert before["events"] == after["events"]
    request = json.loads(build_request(analysis))
    assert request["versions"][1]["score"]["hihat"] == "..X...X...X...X."
    assert "score" not in json.loads(build_request(analysis, include_score=False))["versions"][1]


def test_live_runs_are_limited(monkeypatch):
    monkeypatch.setattr("sys.argv", ["evolution_benchmark.py", "--live"])
    with pytest.raises(SystemExit):
        evolution_benchmark.main()
    with pytest.raises(ValueError):
        load_cases(["missing"])
