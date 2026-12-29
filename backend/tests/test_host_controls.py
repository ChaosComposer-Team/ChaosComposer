"""Host pause for every timer, and the shared awards show after the last vote."""
from datetime import datetime, timedelta, timezone
import json

import azure.functions as func
import pytest

from game.pause import pause_game, resume_game
from game.reveal import build_reveal, current_stage, shift_reveal
from gameplay_service import (
    execute_advance_round, execute_end_game, execute_pause, execute_submit_pattern, reconcile_room, room_doc_to_game_state,
)
from test_endgame import call, ending, enter_guessing, enter_voting, expire_stage  # noqa: F401 -- shared fixtures
from test_gameplay_integration import FakeSignalROut, _make_json_req, setup_composing_room
from test_musical_reveal import played, seconds  # noqa: F401 -- shared fixtures

KICK = {"tempo": 120, "tracks": [{"instrument": "kick", "steps": [True, False] * 8}]}


def pause(room, paused=True, pid="p1"):
    code, _, tokens, rooms, chains = room
    out = FakeSignalROut()
    response = execute_pause(_make_json_req("POST", "/pause", tokens[pid], {"paused": paused}), code, out, rooms, chains)
    return response.status_code, json.loads(response.get_body()), out.payloads


def rewind(room, minutes):
    """Make the pause look as if it had started `minutes` earlier, together with the whole stage."""
    code, _, _, rooms, _ = room
    doc, length = rooms.get_room(code), timedelta(minutes=minutes)

    def earlier(value):
        return (datetime.fromisoformat(value.replace("Z", "+00:00")) - length).isoformat()

    doc["paused_at"] = earlier(doc["paused_at"])
    doc["state"]["round_deadline"] = earlier(doc["state"]["round_deadline"])
    if doc.get("round_started_at"):
        doc["round_started_at"] = earlier(doc["round_started_at"])
    rooms.save_room(doc)


def left(state):
    return datetime.fromisoformat(state["round_deadline"].replace("Z", "+00:00")) - datetime.now(timezone.utc)


def submit(room, pid):
    code, _, tokens, rooms, chains = room
    game = room_doc_to_game_state(rooms.get_room(code))
    from game.lifecycle import get_player_assignment
    body = {"chain_id": get_player_assignment(game, pid), "expected_round": 1, "submission_id": f"s-{pid}", "pattern": KICK}
    return execute_submit_pattern(_make_json_req("POST", "/submissions", tokens[pid], body), code, FakeSignalROut(), rooms, chains)


def test_only_the_host_can_pause_and_repeating_is_harmless():
    room = setup_composing_room()
    assert pause(room, pid="p2")[0] == 403
    status, state, events = pause(room)
    assert status == 200 and state["paused_at"] and events
    again = pause(room)
    assert again[1]["state_version"] == state["state_version"] and again[1]["paused_at"] == state["paused_at"] and not again[2]
    code, _, tokens, rooms, chains = room
    bad = execute_pause(_make_json_req("POST", "/pause", tokens["p1"], {"paused": "yes"}), code, FakeSignalROut(), rooms, chains)
    assert bad.status_code == 422


def test_the_room_endpoint_shows_the_pause(monkeypatch):
    import function_app
    code, _, tokens, rooms, _ = room = setup_composing_room()
    monkeypatch.setattr(function_app, "get_room_repository", lambda: rooms)

    def paused_at():
        request = func.HttpRequest("GET", "/session", headers={"X-Player-Token": tokens["p2"]}, route_params={"session_code": code}, body=b"")
        return json.loads(function_app.get_session(request).get_body())["paused_at"]

    assert paused_at() is None
    pause(room)
    assert paused_at()
    pause(room, False)
    assert paused_at() is None


def test_a_paused_round_never_expires_and_resumes_with_the_same_time_left():
    room = setup_composing_room()
    code, _, _, rooms, chains = room
    before = left(pause(room)[1])
    rewind(room, 10)
    state, events = reconcile_room(code, rooms, chains, expired_only=True)
    assert state.status == "composing" and not events
    status, state, events = pause(room, False)
    assert status == 200 and state["paused_at"] is None and events
    assert "paused_at" not in rooms.get_room(code)
    assert abs(left(state) - before) < timedelta(seconds=2)


def test_work_is_saved_during_a_pause_and_the_round_moves_on_after_it():
    room = setup_composing_room()
    code, players, _, rooms, _ = room
    pause(room)
    rewind(room, 10)
    assert all(submit(room, player["player_id"]).status_code == 200 for player in players)
    state = rooms.get_room(code)["state"]
    assert state["status"] == "composing" and state["current_round"] == 1 and len(state["submitted_player_ids"]) == len(players)
    assert pause(room, False)[1]["current_round"] == 2


def test_advancing_or_ending_the_game_ends_the_pause():
    room = setup_composing_room()
    code, _, tokens, rooms, chains = room
    version = pause(room)[1]["state_version"]
    response = execute_advance_round(_make_json_req("POST", "/advance", tokens["p1"], {"expected_state_version": version}),
                                     code, FakeSignalROut(), rooms, chains)
    state = json.loads(response.get_body())
    assert state["current_round"] == 2 and state["paused_at"] is None and left(state) > timedelta(minutes=3)
    pause(room)
    execute_end_game(_make_json_req("POST", "/end", tokens["p1"], {}), code, FakeSignalROut(), rooms)
    assert "paused_at" not in rooms.get_room(code)
    assert pause(room)[0] == 409


def test_guesses_wait_for_the_end_of_the_pause(ending):  # noqa: F811
    enter_guessing(ending)
    pause(ending)
    for pid in ("p2", "p3"):
        assert call(ending, pid, "guess", text="A guess")[0] == 200
    state = call(ending)[1]
    assert state["stage"] == "guessing" and state["room"]["paused_at"] and state["guess_progress"]["submitted"] == 2
    assert pause(ending, False)[1]["status"] == "guess_reveal"


def test_listening_playback_moves_with_the_pause(ending):  # noqa: F811
    code, _, _, rooms, _ = ending
    game = room_doc_to_game_state(rooms.get_room(code))
    started, deadline, now = game.endgame["tracks"]["chain_1"]["playback_started_at"], game.round_deadline, datetime.now(timezone.utc)
    assert pause_game(game, now) and resume_game(game, now + timedelta(seconds=30))
    moved = datetime.fromisoformat(game.endgame["tracks"]["chain_1"]["playback_started_at"]) - datetime.fromisoformat(started)
    assert moved == game.round_deadline - deadline == timedelta(seconds=30)


def test_reveal_continues_at_the_same_place_after_a_pause():
    start = datetime(2027, 1, 1, tzinfo=timezone.utc)
    reveal = build_reveal([120, 120, 120], start)
    paused_at = datetime.fromisoformat(reveal["stages"][2]["play_at"]) + timedelta(seconds=3)
    after = shift_reveal(reveal, paused_at, timedelta(minutes=5))
    assert after["stages"][:2] == reveal["stages"][:2] and after["stages"][2]["start_at"] == reveal["stages"][2]["start_at"]
    resumed = paused_at + timedelta(minutes=5)
    assert current_stage(after, resumed) == 2
    assert resumed - datetime.fromisoformat(after["stages"][2]["play_at"]) == timedelta(seconds=3)
    assert [seconds(stage) for stage in after["stages"][3:]] == [seconds(stage) for stage in reveal["stages"][3:]]


def test_paused_reveal_releases_nothing_new(played):  # noqa: F811
    played.enter_reveal()
    game = room_doc_to_game_state(played.room)
    pause_game(game, played.at(1))
    doc = played.room
    doc["paused_at"] = game.paused_at.isoformat()
    played.rooms.save_room(doc)
    state = played.call(now=played.at(4))[1]
    assert state["stage"] == "prompt_reveal" and state["reveal"]["stage_index"] == 1 and len(state["chain"]["versions"]) == 1
    status, state = played.call(action="reveal_next", reveal_index=1, now=played.at(4))
    assert status == 200 and state["room"]["paused_at"] is None and state["reveal"]["stage_index"] == 2


def finish(ending):  # noqa: F811
    for _ in range(4):
        while call(ending)[1]["stage"] != "voting":
            expire_stage(ending)
        expire_stage(ending)
    state = call(ending)[1]
    assert state["stage"] == "finished"
    return state


def test_awards_show_is_shared_and_controlled_by_the_host(ending):  # noqa: F811
    show = finish(ending)["awards_show"]
    assert (show["slide"], show["auto"], show["slides"]) == (0, True, 4) and show["seconds"] == 6.5
    assert call(ending, "p2", "awards", slide=1, auto=False)[0] == 403
    status, state, events = call(ending, "p1", "awards", slide=1, auto=False)
    assert status == 200 and state["awards_show"]["slide"] == 1 and events
    assert call(ending, "p2")[1]["awards_show"] == state["awards_show"]
    # A double click names the same slide and must not restart its time.
    assert call(ending, "p1", "awards", slide=1, auto=False)[1]["awards_show"] == state["awards_show"]
    assert call(ending, "p1", "awards", slide=1, auto=True)[1]["awards_show"]["auto"] is True
    assert call(ending, "p1", "awards", slide=4, auto=False)[1]["awards_show"]["slide"] == 4
    assert call(ending, "p1", "awards", slide=5, auto=False)[0] == 422
    assert call(ending, "p1", "awards", slide=1)[0] == 422


def test_awards_cannot_start_early_or_after_an_early_end(ending):  # noqa: F811
    assert call(ending, "p1", "awards", slide=1, auto=False)[0] == 409
    code, _, tokens, rooms, _ = ending
    execute_end_game(_make_json_req("POST", "/end", tokens["p1"], {}), code, FakeSignalROut(), rooms)
    assert "awards_show" not in call(ending)[1]


def test_players_who_know_the_prompt_are_told_why(ending):  # noqa: F811
    enter_guessing(ending)
    chains = {pid: call(ending, pid)[1]["chain"] for pid in ("p1", "p2", "p3", "p4")}
    roles = {pid: chain.get("known_prompt_role") for pid, chain in chains.items()}
    assert roles["p1"] == "author" and sorted(filter(None, roles.values())) == ["author", "composer"]
    assert all(("known_prompt" in chain) == ("known_prompt_role" in chain) for chain in chains.values())


@pytest.mark.parametrize("count, accepted", [(129, True), (512, True), (513, False)])
def test_note_limit_leaves_room_for_dense_piano_parts(count, accepted):
    from pydantic import ValidationError
    from models import MusicalPatternV2
    pattern = {"schema_version": "2.0", "tempo": 120, "tracks": [{
        "instrument": "piano", "steps": [True] * 16,
        "notes": [{"pitch": 20 + n // 16, "start": n % 16, "duration": 1} for n in range(count)]}]}
    if accepted:
        assert len(MusicalPatternV2.model_validate(pattern).tracks[0].notes) == count
    else:
        with pytest.raises(ValidationError):
            MusicalPatternV2.model_validate(pattern)
