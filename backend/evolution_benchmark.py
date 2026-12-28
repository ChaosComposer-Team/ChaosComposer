"""Benchmark for the musical evolution analysis. See docs/musical-evolution.md.

python evolution_benchmark.py                          compare measured facts and mocked AI, no network
python evolution_benchmark.py --live --cases a,b,c     real calls through the shared AI service (max. 5 chains)
python evolution_benchmark.py --live --cases a --statistics-only   the same request without the score

A mocked run proves the pipeline, not the quality of AI text.
"""
import argparse
from collections import Counter
from datetime import UTC, datetime
import json
import logging
from pathlib import Path
import re
from time import monotonic
from uuid import uuid4

from ai_service import AIError
from evolution_analysis import (
    PromptReflection, analyse_chain, build_request, check_commentary, fallback_stage, fallback_story, generate_commentary, with_names,
)
from models import MELODIC_INSTRUMENTS

DATASET_PATH = Path(__file__).parent / "evaluation" / "evolution_chains.json"
MAX_LIVE_CHAINS = 5
_PITCH_CLASSES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def _midi(name: str) -> int:
    letter, sharp, octave = re.fullmatch(r"([A-G])(#?)(-?\d)", name).groups()
    return 12 * (int(octave) + 1) + _PITCH_CLASSES[letter] + bool(sharp)


def _track(instrument: str, text: str, legacy: bool) -> dict:
    if legacy or instrument not in MELODIC_INSTRUMENTS:
        track = {"instrument": instrument, "steps": [char == "X" for char in text]}
        return track if legacy else track | {"notes": []}
    notes = []
    for group in text.split():
        start, chord = group.split(":")
        for item in chord.split(","):
            name, duration = item.split("x")
            notes.append({"pitch": _midi(name), "start": int(start) - 1, "duration": int(duration)})
    starts = {note["start"] for note in notes}
    return {"instrument": instrument, "steps": [step in starts for step in range(16)], "notes": notes}


def build_pattern(version: dict) -> dict:
    legacy = bool(version.get("legacy"))
    return {
        "schema_version": "1.0" if legacy else "2.0", "tempo": version["tempo"], "step_count": 16,
        "tracks": [_track(instrument, text, legacy) for instrument, text in version["tracks"].items()],
    }


def build_chain(case: dict, room: str = "TEST") -> dict:
    """The same document shape that the game saves in Cosmos DB."""
    return {
        "id": case["id"], "roomId": room, "session_code": room, "type": "chain", "original_prompt": case["prompt"],
        "versions": [{
            "version_id": f"{case['id']}_v{number}", "submission_id": f"s{number}", "round": number,
            "player_id": version["by"].lower(), "player_name": version["by"], "pattern": build_pattern(version),
            "automatically_generated": bool(version.get("automatic")),
        } for number, version in enumerate(case["versions"], 1)],
    }


def load_cases(names: list[str] | None = None) -> list[dict]:
    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))["chains"]
    unknown = set(names or []) - {case["id"] for case in cases}
    if unknown:
        raise ValueError(f"Unknown cases: {', '.join(sorted(unknown))}")
    return [case for case in cases if not names or case["id"] in names]


def measured_facts(entry: dict) -> dict:
    """The deterministic result in the form of the hand-written expectations."""
    diff, found = entry["diff"], {}
    for key in ("added", "removed"):
        found[key] = dict(Counter(event.instrument for event in diff[key]))
    found["resized"] = dict(Counter(new.instrument for _, new in diff["resized"]))
    found["enter"], found["exit"] = sorted(diff["instruments_added"]), sorted(diff["instruments_removed"])
    if diff["tempo_change"]:
        found["tempo"] = [diff["tempo_change"]["from"], diff["tempo_change"]["to"]]
    if entry["status"] == "unchanged":
        found["unchanged"] = True
    return {key: value for key, value in found.items() if value}


def fact_errors(case: dict, analysis: dict) -> list[str]:
    errors = []
    for entry in analysis["versions"][1:]:
        expected = dict(case["expected"][str(entry["number"])])
        chords = expected.pop("chords", None)
        found = measured_facts(entry)
        if found != expected:
            errors.append(f"version {entry['number']}: expected {expected}, found {found}")
        if chords:
            text = next((fact["text"] for fact in entry["evidence"] if fact["id"].endswith(".chords")), "")
            if not text.endswith(f"from {chords[0]} to {chords[1]}."):
                errors.append(f"version {entry['number']}: expected chords {chords}, found {text!r}")
    if analysis["overall"]["survivors"] != case["survivors"]:
        errors.append(f"expected {case['survivors']} survivors, found {analysis['overall']['survivors']}")
    return errors


class MockAI:
    """Returns the measured commentary as if a model had written it."""

    def __init__(self, analysis):
        self.analysis = analysis

    def generate_structured(self, prompt, schema, **_options):
        if schema is PromptReflection:
            return schema(prompt_reflection="It keeps its own secrets.")
        versions = json.loads(prompt)["versions"]
        story = {"tagline": "", "journey": "", "turning_point": "", "survivor": "Nothing from the first version is left.", "feel": "It feels like a new loop.",
                 "turning_point_version": None}
        story |= {key: value for key, value in fallback_story(self.analysis).items() if value}
        return schema.model_validate({
            "stages": [{**fallback_stage(entry), "musical_change": "Measured on screen.", "version": item["version"]}
                       for item, entry in zip(versions, self.analysis["versions"])],
            "story": story | {"evidence": ["overall.events"]},
        })


class RecordingAI:
    """Pass requests to a service and keep every raw answer for review."""

    def __init__(self, service):
        self.service, self.outputs = service, []

    def generate_structured(self, prompt, schema, **options):
        output = self.service.generate_structured(prompt, schema, **options)
        self.outputs.append(output)
        return output


class _TokenCounter(logging.Handler):
    def __init__(self):
        super().__init__()
        self.tokens = Counter()

    def emit(self, record):
        for name, value in re.findall(r"(prompt_tokens|completion_tokens)=(\d+)", record.getMessage()):
            self.tokens[name] += int(value)


def evaluate_case(case: dict, service=None, *, include_score: bool = True) -> dict:
    """One case. `service=None` uses the mock."""
    chain = build_chain(case)
    analysis = analyse_chain(chain)
    recorder = RecordingAI(service or MockAI(analysis))
    counter, ai_logger = _TokenCounter(), logging.getLogger("ai_service")
    ai_logger.addHandler(counter)
    previous_level = ai_logger.level
    ai_logger.setLevel(logging.INFO)
    base = {"id": case["id"], "tests": case["tests"], "fact_errors": fact_errors(case, analysis), "versions": len(analysis["versions"]),
            "request_bytes": len(build_request(analysis, include_score=include_score).encode())}
    started = monotonic()
    try:
        result = generate_commentary(
            analysis, case["prompt"], recorder, correlation_id=uuid4(), include_score=include_score,
            automatic={version["version_id"] for version in chain["versions"] if version["automatically_generated"]},
        )
    except AIError as exc:
        # One blocked or failed chain must not lose the others. The game shows the measured text here.
        return base | {"error": exc.code, "calls": 0, "stages_accepted_first": 0, "stages_accepted": 0,
                       "story_accepted": False, "problems_left": [], "seconds": round(monotonic() - started, 1)}
    finally:
        ai_logger.removeHandler(counter)
        ai_logger.setLevel(previous_level)
    seconds = monotonic() - started
    first_stages, first_story, first_problems = check_commentary(recorder.outputs[0], analysis)
    names = {alias: next(version["by"] for version in case["versions"] if version["by"].lower() == player)
             for player, alias in analysis["aliases"].items()}
    return base | {
        "calls": result.calls, "seconds": round(seconds, 1), **counter.tokens,
        "stages_accepted_first": len(first_stages), "stages_accepted": len(result.stages),
        "story_accepted_first": first_story is not None, "story_accepted": result.story is not None,
        "problems_first": [f"{part}: {problem}" for part, problem in first_problems],
        "problems_left": [f"{part}: {problem}" for part, problem in result.problems],
        "stages": {number: with_names(stage, names) for number, stage in sorted(result.stages.items())},
        "story": with_names(result.story, names) if result.story else None,
        "raw_answers": [output.model_dump() for output in recorder.outputs] if service else [],
    }


def summarise(rows: list[dict]) -> dict:
    versions = sum(row["versions"] for row in rows)
    return {
        "chains": len(rows), "versions": versions, "chains_with_fact_errors": sum(bool(row["fact_errors"]) for row in rows),
        "stages_accepted_first": f"{sum(row['stages_accepted_first'] for row in rows)}/{versions}",
        "stages_accepted": f"{sum(row['stages_accepted'] for row in rows)}/{versions}",
        "stories_accepted": f"{sum(row['story_accepted'] for row in rows)}/{len(rows)}",
        "calls": sum(row["calls"] for row in rows),
        "prompt_tokens": sum(row.get("prompt_tokens", 0) for row in rows),
        "completion_tokens": sum(row.get("completion_tokens", 0) for row in rows),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--cases", help="comma-separated case IDs")
    parser.add_argument("--statistics-only", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    cases = load_cases(args.cases.split(",") if args.cases else None)
    service = None
    if args.live:
        if len(cases) > MAX_LIVE_CHAINS:
            parser.error(f"Choose at most {MAX_LIVE_CHAINS} cases for a live run.")
        from ai_service import get_ai_service
        service = get_ai_service()
    rows = [evaluate_case(case, service, include_score=not args.statistics_only) for case in cases]
    report = {
        "mode": "live" if args.live else "mock", "score_included": not args.statistics_only,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"), "summary": summarise(rows), "results": rows,
    }
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
        print(json.dumps(report["summary"], indent=2))
    else:
        print(text)


if __name__ == "__main__":
    main()
