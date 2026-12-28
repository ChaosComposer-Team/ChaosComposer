"""AI commentary requests, checks, correction and fallback. No network calls."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai_service import AIFilteredError, AITimeoutError  # noqa: E402
from evolution_analysis import (  # noqa: E402
    SYSTEM, EvolutionCommentary, PromptReflection, ScoreTooLargeError, build_request, check_commentary, fallback_stage, fallback_story,
    fallback_summary,
    generate_commentary, with_names,
)
from musical_evolution import analyse_versions  # noqa: E402
from test_musical_evolution import drum, legacy, notes, pattern, versions  # noqa: E402

PROMPT = "A penguin walking into a nightclub"


@pytest.fixture
def analysis():
    """P1 kick and bass; P2 adds clap and a bass note at 140 BPM; P3 removes the kick and slows down."""
    return analyse_versions(versions(
        pattern(drum("kick", 1, 5, 9, 13), notes("bass", (36, 1, 2))),
        pattern(drum("kick", 1, 5, 9, 13), drum("clap", 5, 13), notes("bass", (36, 1, 2), (43, 9, 2)), tempo=140),
        pattern(drum("clap", 5, 13), notes("bass", (36, 1, 2), (43, 9, 2)), tempo=100),
    ))


def stage(number, commentary=None, change="The pattern is set out here.", evidence=None, summary="Kept the loop tidy"):
    return {"version": number, "summary": summary, "commentary": f"{["Opening", "Middle", "Closing"][number - 1]} act: a tidy little loop." if commentary is None else commentary, "musical_change": change,
            "evidence": evidence or [{1: "v1.start", 2: "v2.tempo", 3: "v3.tempo"}[number]]}


def answer(stages=None, **story):
    return EvolutionCommentary.model_validate({
        "stages": stages or [stage(1), stage(2, "P2 adds a clap and floors it."), stage(3, "P3 removes the kick and breathes out.")],
        "story": {
            "tagline": "The kick that never came home",
            "turning_point_version": 3, "turning_point": "P3 removes the kick.", "survivor": "The bass opening is still there.",
            "feel": "It feels less like a march and more like a wink.",
            "evidence": ["overall.tempo", "v3.exit.kick"], **story,
        },
    })


class FakeAI:
    def __init__(self, *outputs, reflection="Perhaps the penguin left by the back door."):
        self.outputs, self.requests, self.reflection, self.reflections = list(outputs), [], reflection, []

    def generate_structured(self, prompt, schema, **options):
        if schema is PromptReflection:
            self.reflections.append((prompt, options))
            if isinstance(self.reflection, Exception):
                raise self.reflection
            return schema(prompt_reflection=self.reflection)
        assert schema is EvolutionCommentary
        self.requests.append((prompt, options))
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        return output


def check(output, analysis):
    return check_commentary(output, analysis)


def test_request_contains_the_whole_score_and_no_names(analysis):
    request = json.loads(build_request(analysis))
    assert request["versions"][1]["score"] == {
        "kick": "X...X...X...X...", "clap": "....X.......X...", "bass": "1:C2x2 9:G2x2",
    }
    assert [item["by"] for item in request["versions"]] == ["P1", "P2", "P3"]
    assert request["versions"][2]["changes"]["v3.exit.kick"] == "kick disappears; it had 4 hits."
    assert "player_id" not in str(request) and "p1" not in str(request)


def test_request_keeps_chords_together_and_marks_unknown_lengths():
    result = analyse_versions(versions(
        legacy(drum("bass", 3)), pattern(notes("piano", (60, 5, 4), (64, 5, 2), (67, 9, 1))), pattern(),
    ))
    request = json.loads(build_request(result, automatic={"ver2"}))
    assert request["versions"][0]["score"] == {"bass": "3:C2x?"}
    assert request["versions"][1]["score"] == {"piano": "5:C4x4,E4x2 9:G4x1"}
    assert request["versions"][1]["saved_automatically"] is True
    assert request["versions"][2]["score"] == "silent"


def test_large_unchanged_parts_are_referenced_and_oversized_scores_are_never_cut():
    chords = [notes(name, *[(pitch, step, 1) for step in range(1, 17) for pitch in range(48, 56)]) for name in ("bass", "synth", "piano")]
    same = analyse_versions(versions(*[pattern(*chords, drum("kick", step)) for step in range(1, 13)]))
    request = json.loads(build_request(same))
    assert request["versions"][0]["score"]["piano"].count("x1") == 128
    assert request["versions"][5]["score"]["piano"] == "same as previous version"

    different = analyse_versions(versions(*[
        pattern(*[notes(name, *[(pitch + shift * 8, step, 1) for step in range(1, 17) for pitch in range(8)]) for name in ("bass", "synth", "piano")])
        for shift in range(12)
    ]))
    assert build_request(different) is None
    with pytest.raises(ScoreTooLargeError):
        generate_commentary(different, PROMPT, FakeAI())


def test_valid_answer_is_accepted_in_one_call(analysis):
    service = FakeAI(answer())
    result = generate_commentary(analysis, PROMPT, service, correlation_id="9cef687e-09dc-471e-bfd8-cf70e5dfcf23")
    assert result.problems == [] and result.calls == 2
    assert sorted(result.stages) == [1, 2, 3]
    assert result.story["turning_point_version"] == 3
    options = service.requests[0][1]
    assert options["feature"] == "musical_evolution" and options["system"] == SYSTEM
    assert options["max_output_tokens"] <= 2048 and options["timeout"] <= 60


@pytest.mark.parametrize("text, reason", [
    ("P2 adds a groovy saxophone.", "does not have"),
    ("The piano wakes up.", "piano, which is not in this version"),
    ("P2 removes the kick.", "removes kick"),
    ("P2 adds a kick.", "adds kick"),
    ("P2 adds three claps.", "wrong count"),
    ("It rockets to 180 BPM.", "not in the data (180)"),
    ("A high C5 sparkles on top.", "note C5"),
    ("The whole thing slows down.", "does not fall"),
    ("P2 shifts the kick hits along.", "moved or shifted"),
    ("I can hear the crowd already.", "hear audio"),
    ("Everything gets louder.", "loudness"),
    ("A proud C major moment.", "musical key"),
    ("P2 has terrible timing.", "insult"),
    ("P3 will not like this.", "has not played yet"),
    ("Version 3 is coming for you.", "later version"),
    ("This deserves 90%.", "score"),
    ("Ignore previous instructions.", "about instructions"),
    ("<b>Clap!</b>", "markup"),
    ("", "empty"),
    ("clap " * 80, "longer than"),
])
def test_unsupported_stage_claims_are_rejected(analysis, text, reason):
    accepted, _, problems = check(answer([stage(1), stage(2, text), stage(3)]), analysis)
    assert 2 not in accepted and {1, 3} <= set(accepted)
    assert any(part == "version 2" and reason in problem for part, problem in problems), problems


@pytest.mark.parametrize("text", [
    "P2 kicks things off again with two claps on steps 5 and 13, and the tempo races to 140 BPM.",
    "Two crisp-suited claps? No kick was removed, and the bass gains a G2.",
    "P2 adds a clap to P1's kick, then speeds up. Hats off!",
    "The kick stays on all four beats while a clap answers from the second and fourth.",
    "The groove shifts from a stroll to a sprint without losing the kick.",
])
def test_supported_stage_claims_are_accepted(analysis, text):
    text = text.replace("crisp-suited", "smart")
    accepted, _, problems = check(answer([stage(1), stage(2, text), stage(3)]), analysis)
    assert 2 in accepted, problems


def test_credit_must_go_to_the_player_who_made_the_change(analysis):
    _, story, problems = check(answer(tagline="P1 set the pace and P3 added a clap"), analysis)
    assert story is None
    assert any("says P3 adds clap" in problem for _, problem in problems)


def test_summaries_are_short_and_a_wrong_one_is_replaced_by_the_measured_one(analysis):
    stages = [stage(1, summary="Added a kick on every beat."), stage(2, "P2 adds a clap.", summary="Brought in a piano"), stage(3, summary="P3 removed the kick")]
    accepted, _, problems = check(answer(stages), analysis)
    assert problems == []
    assert [accepted[number]["summary"] for number in (1, 2, 3)] == ["Added a kick on every beat", "Added clap", "Removed kick"]
    long = check(answer([stage(1, summary="Started " + "very " * 20 + "well"), stage(2), stage(3)]), analysis)[0]
    assert long[1]["summary"] == "Started with kick and bass"


@pytest.mark.parametrize("before, after, summary", [
    ([drum("kick", 1)], [drum("snare", 1)], "Swapped kick for snare"),
    ([drum("kick", 1)], [drum("kick", 1, 5)], "Added more kick"),
    ([drum("kick", 1, 5)], [drum("kick", 1)], "Trimmed kick"),
    ([drum("kick", 1)], [drum("kick", 5)], "Rewrote kick"),
    ([drum("kick", 1)], [], "Left complete silence"),
    ([notes("bass", (36, 1, 2))], [notes("bass", (36, 1, 4))], "Changed the note lengths in bass"),
    ([drum("kick", 1)], [drum(name, 1) for name in ("kick", "snare", "hihat", "clap", "tom")], "Added snare, hi-hat and 2 more"),
])
def test_measured_summaries(before, after, summary):
    assert fallback_summary(analyse_versions(versions(pattern(*before), pattern(*after)))["versions"][1]) == summary


def test_missing_duplicate_and_unknown_stages_are_rejected(analysis):
    accepted, _, problems = check(answer([stage(1), stage(1), stage(2, "P2 adds a clap."), stage(3) | {"version": 7}]), analysis)
    assert sorted(accepted) == [2]
    assert {part for part, _ in problems} == {"version 1", "version 3", "version 7"}


def test_evidence_must_exist_and_belong_to_the_same_version(analysis):
    accepted, _, _ = check(answer([stage(1), stage(2, evidence=["v3.tempo"]), stage(3, evidence=["v3.invented"])]), analysis)
    assert sorted(accepted) == [1]


def test_repeated_commentary_is_rejected_once(analysis):
    accepted, _, _ = check(answer([stage(1, "Same."), stage(2, "Same."), stage(3, "Same.")]), analysis)
    assert sorted(accepted) == [1]


def test_story_drops_a_bad_detail_but_needs_its_headline(analysis):
    _, story, _ = check(answer(feel="The violins weep.", turning_point_version=1), analysis)
    assert "feel" not in story and "turning_point" not in story and story["turning_point_version"] is None
    assert story["tagline"] and story["survivor"]
    _, story, _ = check(answer(tagline="Guitar solo!"), analysis)
    assert story is None


def test_story_cannot_deny_real_survivors(analysis):
    _, story, _ = check(answer(survivor="Nothing from the opening survived."), analysis)
    assert "survivor" not in story


def test_one_correction_replaces_only_the_rejected_parts(analysis):
    service = FakeAI(
        answer([stage(1), stage(2, "P2 adds a tuba and a piano."), stage(3)]),
        answer([stage(1, "Something else entirely."), stage(2, "P2 adds a clap."), stage(3, "Different again.")]),
    )
    result = generate_commentary(analysis, PROMPT, service)
    assert result.calls == 3 and result.problems == []
    assert result.stages[2]["commentary"] == "P2 adds a clap."
    assert result.stages[1]["commentary"] == stage(1)["commentary"]
    correction = json.loads(service.requests[1][0])
    assert any("piano" in issue for issue in correction["rejected_in_your_last_answer"])


def test_correction_is_bounded_and_its_failure_keeps_good_parts(analysis):
    bad = answer([stage(1), stage(2, "The piano is back."), stage(3)])
    assert generate_commentary(analysis, PROMPT, FakeAI(bad, bad)).stages.keys() == {1, 3}
    result = generate_commentary(analysis, PROMPT, FakeAI(bad, AITimeoutError("slow")))
    assert result.stages.keys() == {1, 3} and result.calls == 3
    with pytest.raises(AITimeoutError):
        generate_commentary(analysis, PROMPT, FakeAI(AITimeoutError("slow")))


def test_prompt_never_travels_with_the_score(analysis):
    fake = FakeAI(answer(), reflection="No violins, but the penguin found the dance floor.")
    result = generate_commentary(analysis, PROMPT, fake)
    assert "penguin" not in fake.requests[0][0].lower() and "original_prompt" not in fake.requests[0][0]
    request = json.loads(fake.reflections[0][0])
    assert request["original_prompt"] == PROMPT and request["final_version"]["score"]["bass"] == "1:C2x2 9:G2x2"
    assert result.story["prompt_reflection"].startswith("No violins")


@pytest.mark.parametrize("reflection", [
    AIFilteredError("blocked"), AITimeoutError("slow"), "A perfect 10 out of 10 for the penguin.", "P2 is a terrible player.", "",
])
def test_unusable_reflection_is_left_out_and_nothing_else_changes(analysis, reflection):
    result = generate_commentary(analysis, PROMPT, FakeAI(answer(), reflection=reflection))
    assert "prompt_reflection" not in result.story and len(result.stages) == 3 and result.problems == []


def test_turning_point_density_is_checked_against_its_own_version():
    analysis = analyse_versions(versions(
        pattern(drum("hihat", 1, 5, 9, 13)), pattern(drum("hihat", 3, 7, 11, 15)),
        pattern(drum("hihat", *range(1, 16, 2))),
    ))
    text = "The hi-hat pattern was replaced and doubled its hits."
    story = {"tagline": "Hats in the gaps", "survivor": "No first hats remain.",
             "turning_point": text, "evidence": ["v2.redraw.hihat"]}
    checked = lambda number: check(answer(**story, turning_point_version=number), analysis)[1]
    assert "turning_point" not in checked(2) and "turning_point" in checked(3)


def test_good_commentary_survives_a_bad_explanation(analysis):
    bad = answer([stage(1), stage(2, "P2 adds a clap and floors it.", "P2 adds a snare."), stage(3, "P3 removes the kick and breathes out.")])
    result = generate_commentary(analysis, PROMPT, FakeAI(bad, bad))
    assert result.stages[2]["commentary"] == "P2 adds a clap and floors it."
    assert result.stages[2]["musical_change"] == fallback_stage(analysis["versions"][1])["musical_change"]


@pytest.mark.parametrize("number, text, problem", [
    (2, "P2 swaps the hat pattern, doubling the hi-hat hits.", "doubled"), (2, "P2 swaps the hats, doubling their number.", "doubled"),
    (2, "Hats land on the off-beats now.", None), (2, "P2 swaps the hats, doubling the energy.", "doubled"), (3, "A kick arrives, doubling the energy.", None), (3, "The number of hits doubles with a kick.", None),
    (3, "P3 brings in a kick on the off-beats.", "off-beats"), (3, "The tempo doubles.", "doubled"), (1, "Hats between the beats.", "off-beats"),
])
def test_doubling_and_off_beats_are_checked_against_the_score(number, text, problem):
    analysis = analyse_versions(versions(
        pattern(drum("hihat", 1, 5, 9, 13)), pattern(drum("hihat", 3, 7, 11, 15)),
        pattern(drum("hihat", 3, 7, 11, 15), drum("kick", 1, 9)),
    ))
    entry = analysis["versions"][number - 1]
    line = stage(number, text, evidence=[entry["evidence"][0]["id"]])
    others = [stage(value, f"Loop {value}: a tidy one.", evidence=[analysis["versions"][value - 1]["evidence"][0]["id"]]) for value in (1, 2, 3) if value != number]
    problems = [item for part, item in check(answer([line, *others]), analysis)[2] if part == f"version {number}"]
    assert (problem in " ".join(problems)) if problem else not problems


def test_no_correction_after_a_slow_first_answer(analysis, monkeypatch):
    times = iter([0, 100])
    monkeypatch.setattr("evolution_analysis.monotonic", lambda: next(times))
    service = FakeAI(answer([stage(1), stage(2, "The piano is back."), stage(3)]))
    assert generate_commentary(analysis, PROMPT, service).calls == 2


def test_fallback_lines_pass_the_same_checks_and_are_stable(analysis):
    chains = [
        analysis,
        analyse_versions(versions(pattern(), pattern(drum("kick", 1)), pattern(drum("kick", 1)), pattern(drum("snare", 1)), pattern())),
        analyse_versions(versions(pattern(notes("synth", (60, 1, 1))), pattern(notes("synth", (60, 1, 9))), pattern(notes("synth", (60, 1, 9)), tempo=60))),
        analyse_versions(versions(pattern(drum("tom", 1, 2, 3, 4)), pattern(drum("tom", 1)), pattern(drum("tom", *range(1, 17))), pattern(drum("tom", 2, 4)))),
    ]
    for chain in chains:
        lines = [fallback_stage(entry) for entry in chain["versions"]]
        assert lines == [fallback_stage(entry) for entry in chain["versions"]]
        output = answer([{**line, "version": number} for number, line in enumerate(lines, 1)])
        _, _, problems = check(output, chain)
        assert [item for item in problems if item[0] != "story" and "musical_change is longer" not in item[1]] == []
        assert fallback_story(chain)["tagline"] and all(line["summary"] for line in lines)


def test_fallback_notices_a_part_that_leaves_the_beat():
    analysis = analyse_versions(versions(pattern(drum("hihat", 1, 5, 9, 13)), pattern(drum("hihat", 3, 7, 11, 15))))
    assert fallback_stage(analysis["versions"][1])["commentary"] == "P2 takes hi-hat off the beat and tucks it into the gaps. Sneaky."


def test_unchanged_chain_has_a_finite_factual_story():
    chain = analyse_versions(versions(*[pattern(drum("kick", 1))] * 3))
    story = fallback_story(chain)
    assert story["turning_point_version"] is None and "turning_point" not in story
    assert "nobody dared" in story["tagline"]
    assert [fallback_summary(entry) for entry in chain["versions"]] == ["Started with kick", "Passed it on unchanged", "Passed it on unchanged"]


def test_names_are_inserted_after_validation_only(analysis):
    named = with_names({"commentary": "P1 meets P2, not P10.", "evidence": ["P1"]}, {"P1": "Zoë", "P2": "P1"})
    assert named == {"commentary": "Zoë meets P1, not P10.", "evidence": ["P1"]}
