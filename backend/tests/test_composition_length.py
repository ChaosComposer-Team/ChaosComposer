"""One to four bars: the host's setting, saved patterns, the evolution facts and the reveal schedule."""
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

import azure.functions as func
from pydantic import ValidationError
import pytest

from ending_helpers import finish_by_deadlines
from evolution_analysis import analyse_chain, build_request, score_line, system_text
from evolution_service import project_versions
from game.lifecycle import reset_game_for_play_again
from game.reveal import INTRO_SECONDS, build_reveal, reveal_deadline
from gameplay_service import (
    execute_get_assignment, execute_reveal, execute_start_game, execute_submit_pattern, reconcile_room, room_doc_to_game_state,
)
from models import StartGameRequest, parse_musical_pattern
from musical_evolution import analyse_versions, read_snapshot, rhythm_period
from starter_composition import StarterResult, generate_starter
from test_gameplay_integration import FakeSignalROut, setup_composing_room

ALL_BARS = [1, 2, 3, 4]


def drum(instrument, bars, *starts):
    return {"instrument": instrument, "steps": [step in starts for step in range(16 * bars)], "notes": []}


def melody(instrument, bars, *values):
    """Each value is (pitch, zero-based start, duration)."""
    starts = {start for _, start, _ in values}
    return {"instrument": instrument, "steps": [step in starts for step in range(16 * bars)],
            "notes": [{"pitch": pitch, "start": start, "duration": duration} for pitch, start, duration in values]}


def music(bars, *tracks, tempo=120):
    return {"schema_version": "2.0", "tempo": tempo, "step_count": 16 * bars, "tracks": list(tracks) or [drum("kick", bars)]}


def request(token, body=None):
    return func.HttpRequest("POST" if body else "GET", "/", headers={"X-Player-Token": token},
                            body=json.dumps(body).encode() if body else b"")


def lobby_room(**state):
    code, players, tokens, rooms, chains = setup_composing_room()
    room = rooms.get_room(code)
    room["state"] |= {"status": "lobby", "current_round": 0, "total_rounds": 0, "prompted_player_ids": [], **state}
    room |= {"round_index": None, "player_order": [], "chain_ids": [], "initial_assignments": {}, "prompt_chain_ids": {}}
    rooms.save_room(room)
    return code, tokens, rooms, chains


def composing_room(bars):
    code, players, tokens, rooms, chains = setup_composing_room()
    room = rooms.get_room(code)
    room["bars"] = room["state"]["bars"] = bars
    rooms.save_room(room)
    return code, players, tokens, rooms, chains


def submit(code, token, rooms, chains, round_number, value, submission="s"):
    assignment = json.loads(execute_get_assignment(request(token), code, rooms, chains).get_body())["assignment"]
    body = {"chain_id": assignment["chain_id"], "expected_round": round_number,
            "submission_id": f"{submission}{round_number}", "pattern": value}
    return assignment, execute_submit_pattern(request(token, body), code, FakeSignalROut(), rooms, chains)


# --- Host setting ---------------------------------------------------------------

@pytest.mark.parametrize("mode", ["player_created", "ai_secret"])
@pytest.mark.parametrize("bars", ALL_BARS)
def test_host_choice_is_saved_and_shown_to_every_player(bars, mode):
    code, tokens, rooms, chains = lobby_room()
    response = execute_start_game(request(tokens["p1"], {"expected_state_version": 2, "bars": bars, "game_mode": mode}),
                                  code, FakeSignalROut(), rooms, chains)
    assert response.status_code == 200 and json.loads(response.get_body())["bars"] == bars
    saved = rooms.get_room(code)
    assert saved["bars"] == saved["state"]["bars"] == saved.state.bars == bars
    if mode == "ai_secret":
        assignment = json.loads(execute_get_assignment(request(tokens["p3"]), code, rooms, chains).get_body())["assignment"]
        assert assignment["kind"] == "prompt" and assignment["bars"] == bars


def test_one_bar_is_the_default_and_only_the_host_can_choose():
    code, tokens, rooms, chains = lobby_room()
    guest = execute_start_game(request(tokens["p2"], {"expected_state_version": 2, "bars": 4}), code, FakeSignalROut(), rooms, chains)
    assert guest.status_code == 403
    response = execute_start_game(request(tokens["p1"], {"expected_state_version": 2}), code, FakeSignalROut(), rooms, chains)
    assert json.loads(response.get_body())["bars"] == 1
    # The length is fixed: a second start is refused.
    again = execute_start_game(request(tokens["p1"], {"expected_state_version": 3, "bars": 2}), code, FakeSignalROut(), rooms, chains)
    assert again.status_code == 409 and rooms.get_room(code)["bars"] == 1


@pytest.mark.parametrize("mode", ["player_created", "ai_secret"])
@pytest.mark.parametrize("enabled", [True, False])
def test_prompt_matching_setting_is_kept_for_the_game_and_the_next_one(enabled, mode):
    code, tokens, rooms, chains = lobby_room(prompt_matching=enabled)
    response = execute_start_game(request(tokens["p1"], {"expected_state_version": 2, "game_mode": mode}), code, FakeSignalROut(), rooms, chains)
    assert json.loads(response.get_body())["prompt_matching"] is enabled
    room = rooms.get_room(code)
    assert room["state"]["prompt_matching"] is enabled
    room["state"]["status"] = "finished"
    game = room_doc_to_game_state(room)
    reset_game_for_play_again(game, "p1")
    assert game.prompt_matching is enabled


def test_a_start_sent_before_the_setting_changed_is_refused():
    code, tokens, rooms, chains = lobby_room(prompt_matching=False, state_version=3)
    response = execute_start_game(request(tokens["p1"], {"expected_state_version": 2}), code, FakeSignalROut(), rooms, chains)
    assert response.status_code == 409 and rooms.get_room(code)["state"]["status"] == "lobby"


@pytest.mark.parametrize("bars", [0, 5, -1, 1.5, "2", True, None])
def test_other_lengths_are_rejected(bars):
    with pytest.raises(ValidationError):
        StartGameRequest(expected_state_version=0, bars=bars)


def test_a_new_game_in_the_same_room_starts_from_the_default():
    code, _, _, rooms, _ = composing_room(4)
    room = rooms.get_room(code)
    room["state"]["status"] = "finished"
    game = room_doc_to_game_state(room)
    assert game.bars == 4
    reset_game_for_play_again(game, "p1")
    assert game.bars == 1


# --- Saved patterns ---------------------------------------------------------------

@pytest.mark.parametrize("bars", ALL_BARS)
def test_patterns_of_every_length_are_valid_up_to_their_last_step(bars):
    last = 16 * bars - 1
    parsed = parse_musical_pattern(music(bars, drum("kick", bars, 0, last), melody("piano", bars, (60, 0, last + 1), (64, last, 1))))
    assert parsed.step_count == 16 * bars and parsed.tracks[1].notes[0].duration == 16 * bars
    with pytest.raises(ValidationError):  # one step too long
        parse_musical_pattern(music(bars, melody("piano", bars, (60, last, 2))))


def test_notes_may_cross_a_bar_line():
    snapshot = read_snapshot(music(2, melody("bass", 2, (36, 14, 6))))
    assert score_line(snapshot, "bass") == "15:C2x6 | -"


@pytest.mark.parametrize("value", [
    {**music(2, drum("kick", 1, 0))},  # tracks shorter than the pattern
    {**music(1, drum("kick", 2, 0))},
    {**music(2), "tracks": [drum("kick", 2), drum("clap", 1)]},
    {**music(1), "step_count": 17, "tracks": [{"instrument": "kick", "steps": [False] * 17, "notes": []}]},
    {**music(5)},
    {"schema_version": "1.0", "tempo": 120, "step_count": 32, "tracks": [{"instrument": "kick", "steps": [False] * 16}]},
])
def test_inconsistent_lengths_are_rejected(value):
    with pytest.raises(ValidationError):
        parse_musical_pattern(value)


def test_old_one_bar_patterns_and_rooms_still_work():
    old = {"schema_version": "1.0", "tempo": 120, "tracks": [{"instrument": "kick", "steps": [True] + [False] * 15}]}
    assert parse_musical_pattern(old).step_count == 16
    code, _, tokens, rooms, chains = setup_composing_room()
    room = rooms.get_room(code)
    assert "bars" not in room and "bars" not in room["state"]
    assert room.state.bars == room_doc_to_game_state(room).bars == 1
    assignment, response = submit(code, tokens["p1"], rooms, chains, 1, old)
    assert assignment["bars"] == 1 and response.status_code == 200


# --- A whole game -------------------------------------------------------------------

@pytest.mark.parametrize("bars", ALL_BARS)
def test_every_contribution_keeps_the_length_through_to_the_results(bars):
    code, players, tokens, rooms, chains = composing_room(bars)
    for round_number in range(1, 5):
        if round_number == 2:  # one player runs out of time, so their version is copied automatically
            for player in players[1:]:
                submit(code, tokens[player["player_id"]], rooms, chains, 2, music(bars, drum("kick", bars, 16 * bars - 1)))
            deadline = datetime.fromisoformat(rooms.get_room(code)["state"]["round_deadline"])
            reconcile_room(code, rooms, chains, expired_only=True, now=deadline + timedelta(seconds=1))
            continue
        for player in players:
            assignment, response = submit(code, tokens[player["player_id"]], rooms, chains, round_number,
                                          music(bars, drum("kick", bars, *range(0, 16 * bars, 4)), melody("piano", bars, (60, 16 * bars - 4, 4))))
            assert response.status_code == 200, response.get_body()
            if round_number > 1:
                assert assignment["pattern"]["step_count"] == 16 * bars
    finish_by_deadlines(code, rooms, chains)
    reveal = json.loads(execute_reveal(request(tokens["p2"]), code, rooms, chains).get_body())
    stages = [stage for chain in reveal["chains"] for stage in chain["stages"]]
    assert len(stages) == 16 and sum(stage["automatically_generated"] for stage in stages) == 1
    assert {stage["pattern"]["step_count"] for stage in stages} == {16 * bars}


@pytest.mark.parametrize("room_bars, sent", [(1, 2), (2, 1), (4, 3)])
def test_a_player_cannot_change_the_length(room_bars, sent):
    code, _, tokens, rooms, chains = composing_room(room_bars)
    assignment, response = submit(code, tokens["p1"], rooms, chains, 1, music(sent, drum("kick", sent, 0)))
    assert response.status_code == 422 and json.loads(response.get_body())["code"] == "invalid_pattern"
    assert chains.get_chain(code, assignment["chain_id"])["versions"] == []
    assert rooms.get_room(code)["state"]["submitted_player_ids"] == []


def test_missing_first_round_is_filled_with_silence_of_the_right_length():
    code, _, _, rooms, chains = composing_room(3)
    deadline = datetime.fromisoformat(rooms.get_room(code)["state"]["round_deadline"])
    reconcile_room(code, rooms, chains, expired_only=True, now=deadline + timedelta(seconds=1))
    pattern = chains.get_chain(code, "chain_1")["versions"][0]["pattern"]
    assert pattern["step_count"] == 48 and pattern["tracks"][0]["steps"] == [False] * 48


# --- Reveal schedule ------------------------------------------------------------------

@pytest.mark.parametrize("bars", ALL_BARS)
@pytest.mark.parametrize("tempos", [[120] * 3, [30, 300, 95.5], [60, 90, 120, 140]])
def test_reveal_plays_every_version_to_its_end(bars, tempos):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    reveal = build_reveal(tempos, start, bars)
    for stage, tempo in zip(reveal["stages"][1:], [*tempos, tempos[-1]]):
        length = (datetime.fromisoformat(stage["end_at"]) - datetime.fromisoformat(stage["play_at"])).total_seconds()
        loop, target = 240 / tempo * bars, 16 if stage["kind"] == "finale" else 8
        assert length / loop == pytest.approx(round(length / loop), abs=1e-4) and length >= target - 1e-3
        # Never more than one play longer than needed, so that slow games do not drag on.
        assert length < target + loop


def test_reveal_length_is_unchanged_for_normal_tempos_and_bounded_for_slow_ones():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    seconds = lambda *args: (reveal_deadline(build_reveal(*args)) - start).total_seconds()  # noqa: E731
    assert seconds([120] * 4, start, 4) == seconds([120] * 4, start, 1)
    assert seconds([30] * 3, start, 4) == pytest.approx(INTRO_SECONDS + 4 * (2.2 + 32))


# --- Evolution facts and AI input -------------------------------------------------------

def saved(*patterns):
    return [{"version_id": f"v{number}", "round": number, "player_id": f"p{number}", "player_name": f"N{number}", "pattern": value}
            for number, value in enumerate(patterns, 1)]


def facts(entry):
    return {item["id"]: item["text"] for item in entry["evidence"]}


def test_changes_name_the_right_bar():
    before = music(3, drum("kick", 3, 0, 16, 32), melody("piano", 3, (60, 0, 4), (60, 32, 4)))
    after = music(3, drum("kick", 3, 0, 16, 32, 44), melody("piano", 3, (60, 0, 4), (60, 32, 8), (64, 36, 2)))
    second = analyse_versions(saved(before, after))["versions"][1]
    text = facts(second)
    assert text["v2.added.kick"] == "kick gains 1 hit: bar 3 step 13."
    assert text["v2.added.piano"] == "piano gains 1 note: E4 at bar 3 step 5."
    assert text["v2.length.piano"] == "piano changes the length of 1 note (in steps): C4 at bar 3 step 1 from 4 to 8."
    assert text["v2.bars"] == "The changed notes and hits start in bar 3. Bars 1 and 2 keep exactly the same notes and hits."
    assert text["v2.density"].endswith("out of 48.")
    assert [event.start for event in second["diff"]["added"]] == [44, 36]


def test_repeated_bars_and_long_rhythms_are_measured():
    two = read_snapshot(music(4, drum("kick", 4, 0, 3, 32, 35), drum("clap", 4, 4, 20, 36, 52)))
    assert rhythm_period(two.of("kick"), two.steps) == 32
    assert rhythm_period(two.of("clap"), two.steps) == 16
    text = facts(analyse_versions(saved(music(4, drum("kick", 4, 0, 3, 32, 35), drum("clap", 4, 4, 20, 36, 52))))["versions"][0])
    assert text["v1.form"] == "Notes and hits starting in each bar: 3, 1, 3, 1. Bars 1 and 3 are identical; bars 2 and 4 are identical."
    assert text["v1.rhythm.kick"] == "kick rhythm repeats exactly every 2 bars."
    assert text["v1.rhythm.clap"] == "clap rhythm repeats exactly every bar."


def test_ai_receives_every_bar_and_one_bar_instructions_stay_the_same():
    first = music(2, drum("kick", 2, 0, 16), melody("piano", 2, (60, 0, 4), (64, 20, 2)))
    chain = {"id": "c", "original_prompt": "x", "versions": saved(first, music(2, drum("kick", 2, 0, 24), first["tracks"][1]))}
    analysis = analyse_chain(chain)
    sent = json.loads(build_request(analysis))["versions"]
    assert sent[0]["score"] == {"kick": "X............... | X...............", "piano": "1:C4x4 | 5:E4x2"}
    assert sent[1]["score"]["kick"] == "X............... | ........X......."
    snapshots = [entry["snapshot"] for entry in analysis["versions"]]
    assert score_line(snapshots[1], "kick", snapshots[0]) == "= | ........X......."
    assert "2 4/4 bars" in system_text(2) and '" | " separates the bars' in system_text(2)
    assert "one 4/4 bar divided into 16 steps" in system_text(1) and "one 4/4 bar divided" not in system_text(2)


def test_a_long_dense_history_still_fits_in_one_request():
    def version(shift):
        return music(4, *[drum(name, 4, *range(shift % 3, 64, 2 + index)) for index, name in enumerate(("kick", "snare", "hihat", "clap"))],
                     *[melody(name, 4, *[(48 + (step + shift) % 12, step, 3) for step in range(0, 60, 4)]) for name in ("bass", "synth", "piano")])
    chain = {"id": "c", "original_prompt": "x", "versions": saved(*[version(number if number % 2 else 0) for number in range(6)])}
    assert build_request(analyse_chain(chain)) is not None


def test_projected_versions_keep_the_full_pattern():
    value = music(4, drum("kick", 4, 63))
    versions, _ = project_versions({"id": "c", "original_prompt": "x", "versions": saved(value)}, released=1)
    assert versions[0]["pattern"]["step_count"] == 64 and versions[0]["pattern"]["tracks"][0]["steps"][63]


# --- Starter -----------------------------------------------------------------------------

def test_starter_fills_the_chosen_length():
    ai = Mock()
    ai.generate_structured.return_value = StarterResult(tempo=100, tracks=[
        {"instrument": "kick", "hits": [0, 47], "notes": []}, {"instrument": "piano", "hits": [], "notes": [{"pitch": 60, "start": 40, "duration": 8}]}])
    pattern = generate_starter("Dreamy", ai, 3)
    assert pattern.step_count == 48 and pattern.tracks[0].steps[47]
    assert "3-bar" in ai.generate_structured.call_args.kwargs["system"] and "0–47" in ai.generate_structured.call_args.kwargs["system"]
    with pytest.raises(ValueError):
        generate_starter("Dreamy", ai, 2)
