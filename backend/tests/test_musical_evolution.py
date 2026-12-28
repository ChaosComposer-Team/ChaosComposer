"""Exact comparisons of saved patterns. Expected values are written by hand."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from musical_evolution import (  # noqa: E402
    analyse_versions, chain_revision, pitch_name, public_facts, read_snapshot, rhythm_period,
)


def drum(instrument, *steps):
    return {"instrument": instrument, "steps": [index + 1 in steps for index in range(16)], "notes": []}


def notes(instrument, *values):
    """Each value is (pitch, one-based step, duration)."""
    starts = {step for _, step, _ in values}
    return {
        "instrument": instrument, "steps": [index + 1 in starts for index in range(16)],
        "notes": [{"pitch": pitch, "start": step - 1, "duration": duration} for pitch, step, duration in values],
    }


def pattern(*tracks, tempo=120, recordings=None):
    value = {"schema_version": "2.0", "tempo": tempo, "step_count": 16, "tracks": list(tracks) or [drum("kick")]}
    return value | ({"recordings": recordings} if recordings else {})


def legacy(*tracks, tempo=120):
    return {"schema_version": "1.0", "tempo": tempo, "step_count": 16,
            "tracks": [{"instrument": track["instrument"], "steps": track["steps"]} for track in tracks]}


def versions(*patterns, players=None):
    players = players or [f"p{index + 1}" for index in range(len(patterns))]
    return [{"version_id": f"ver{index + 1}", "round": index + 1, "player_id": player, "player_name": player, "pattern": value}
            for index, (value, player) in enumerate(zip(patterns, players))]


def compare(*patterns):
    return analyse_versions(versions(*patterns))


def evidence(entry):
    return {item["id"]: item["text"] for item in entry["evidence"]}


def test_percussion_changes_are_exact_and_name_the_steps():
    result = compare(pattern(drum("kick", 1, 5, 9, 13)), pattern(drum("kick", 1, 5, 11), drum("clap", 5)))
    second = result["versions"][1]
    facts = evidence(second)
    assert second["status"] == "changed"
    assert facts["v2.redraw.kick"] == "kick is redrawn: 2 hits out (steps 9, 13), 1 in (step 11), from 4 to 3 hits in total."
    assert facts["v2.enter.clap"] == "clap joins with 1 hit."
    assert second["diff"]["kept"] == 2
    # The data cannot show that a hit moved, so nothing may say so.
    assert not any("move" in text for text in facts.values())


def test_note_length_change_is_separate_from_pitch_change():
    result = compare(
        pattern(notes("piano", (60, 1, 4), (64, 5, 2))),
        pattern(notes("piano", (60, 1, 8), (65, 5, 2))),
    )
    diff = result["versions"][1]["diff"]
    assert [(old.duration, new.duration) for old, new in diff["resized"]] == [(4, 8)]
    assert [event.pitch for event in diff["added"]] == [65]
    assert [event.pitch for event in diff["removed"]] == [64]
    facts = evidence(result["versions"][1])
    assert facts["v2.length.piano"] == "piano changes the length of 1 note (in steps): C4 at step 1 from 4 to 8."
    assert facts["v2.redraw.piano"] == "piano is redrawn: 1 note out (E4 at step 5), 1 in (F4 at step 5), still 2 notes in total."


def test_chords_are_counted_per_instrument_not_across_instruments():
    result = compare(
        pattern(notes("bass", (36, 1, 4)), notes("piano", (60, 1, 4))),
        pattern(notes("bass", (36, 1, 4)), notes("piano", (60, 1, 4), (64, 1, 4), (67, 1, 4))),
    )
    assert [entry["measured"]["chords"] for entry in result["versions"]] == [0, 1]
    assert result["versions"][1]["measured"]["pitch_ranges"]["piano"] == {"lowest": "C4", "highest": "G4"}


def test_tempo_only_change_and_no_change_are_different():
    same = pattern(drum("kick", 1))
    result = compare(same, pattern(drum("kick", 1), tempo=90), pattern(drum("kick", 1), tempo=90))
    assert [entry["status"] for entry in result["versions"]] == ["first", "changed", "unchanged"]
    assert evidence(result["versions"][1])["v2.tempo"] == "Tempo changes from 120 to 90 BPM."
    assert "v3.unchanged" in evidence(result["versions"][2])
    assert result["overall"]["turning_point_version"] == 2


def test_reordered_tracks_and_empty_tracks_are_not_changes():
    result = compare(
        pattern(drum("kick", 1), drum("snare", 5)),
        pattern(drum("snare", 5), drum("tom"), drum("kick", 1)),
    )
    assert result["versions"][1]["status"] == "unchanged"
    assert result["overall"]["turning_point_version"] is None


def test_empty_versions_are_silent_not_unavailable():
    result = compare(pattern(), pattern(drum("kick", 1)), pattern())
    assert [entry["status"] for entry in result["versions"]] == ["first", "changed", "changed"]
    assert "v1.empty" in evidence(result["versions"][0]) and "v3.empty" in evidence(result["versions"][2])
    assert result["overall"]["origins"] == {}


def test_unreadable_music_is_reported_and_never_compared():
    result = compare(pattern(drum("kick", 1)), {"schema_version": "9"}, pattern(drum("kick", 1)))
    assert [entry["status"] for entry in result["versions"]] == ["first", "unavailable", "incomparable"]
    assert public_facts(result["versions"][1])["changes"] is None
    assert result["versions"][2]["diff"] is None
    assert result["overall"]["survivors"] is None


def test_old_format_uses_playback_pitch_but_never_claims_lengths_or_ranges():
    result = compare(
        legacy(drum("kick", 1), drum("bass", 1, 9)),
        pattern(drum("kick", 1), notes("bass", (36, 1, 4), (38, 9, 4))),
    )
    first, second = result["versions"]
    assert first["measured"]["pitch_ranges"] == {}
    assert second["diff"]["resized"] == []
    assert [event.key for event in second["diff"]["added"]] == [("bass", 38, 8)]
    # The old format never recorded C2, so the removal names the step only.
    assert evidence(second)["v2.redraw.bass"] == "bass is redrawn: 1 note out (step 9), 1 in (D2 at step 9), still 2 notes in total."


def test_survivors_origins_and_unchanged_part_across_three_players():
    result = compare(
        pattern(drum("kick", 1, 9), drum("snare", 5)),
        pattern(drum("kick", 1, 9), notes("bass", (36, 1, 4), (38, 5, 4))),
        pattern(drum("kick", 1, 9), drum("snare", 5), notes("bass", (36, 1, 4))),
    )
    overall = result["overall"]
    assert overall["survivors"] == 2
    assert overall["unchanged_instruments"] == ["kick"]
    # The snare returns in version 3, so it is not credited to version 1.
    assert overall["origins"] == {
        ("kick", None, 0): 1, ("kick", None, 8): 1, ("bass", 36, 0): 2, ("snare", None, 4): 3,
    }
    texts = {item["id"]: item["text"] for item in result["evidence"]}
    assert texts["overall.survivors"] == "2 of the 3 original events appear in every version."


def test_same_player_keeps_one_alias_over_two_circles():
    same = pattern(drum("kick", 1))
    result = analyse_versions(versions(*[same] * 6, players=["a", "b", "c"] * 2))
    assert [entry["alias"] for entry in result["versions"]] == ["P1", "P2", "P3"] * 2


def test_versions_are_compared_in_round_order():
    saved = versions(pattern(drum("kick", 1)), pattern(drum("kick", 1, 2)), pattern(drum("kick", 1, 2, 3)))
    result = analyse_versions(saved[::-1])
    assert [entry["version_id"] for entry in result["versions"]] == ["ver1", "ver2", "ver3"]
    assert [len(entry["diff"]["added"]) for entry in result["versions"][1:]] == [1, 1]


def test_recordings_are_counted_and_never_described():
    result = compare(pattern(drum("kick", 1)), pattern(drum("kick", 1), recordings=["a" * 32]))
    assert result["versions"][1]["status"] == "changed"
    assert "not analysed" in evidence(result["versions"][1])["v2.recordings"]


@pytest.mark.parametrize("steps, period", [
    ((), None), (range(1, 17), 1), ((1, 3, 5, 7, 9, 11, 13, 15), 2), ((1, 5, 9, 13), 4), ((5, 13), 8), ((1, 2, 9), None),
])
def test_rhythm_period_only_reports_exact_repeats(steps, period):
    assert rhythm_period(read_snapshot(pattern(drum("kick", *steps))).events) == period


def test_pitch_names_match_the_piano_roll():
    assert [pitch_name(value) for value in (0, 36, 60, 61, 127)] == ["C-1", "C2", "C4", "C#4", "G9"]


def test_public_facts_do_not_mention_later_versions():
    result = compare(pattern(drum("kick", 1)), pattern(drum("clap", 7), tempo=99))
    text = str(public_facts(result["versions"][0]))
    assert "clap" not in text and "99" not in text


def test_revision_changes_with_the_saved_history_only():
    chain = {"original_prompt": "A calm sea", "versions": versions(pattern(drum("kick", 1)), pattern(drum("kick", 2)))}
    revision = chain_revision(chain)
    assert chain_revision(chain | {"versions": chain["versions"][::-1], "_etag": "new"}) == revision
    changed = chain | {"versions": versions(pattern(drum("kick", 1)), pattern(drum("kick", 3)))}
    assert chain_revision(changed) != revision


def test_empty_history_is_accepted():
    assert analyse_versions([])["versions"] == []
