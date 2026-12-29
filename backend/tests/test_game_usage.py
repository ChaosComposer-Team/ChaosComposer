"""The two usage lines of a game. They must be exact, private and written once."""
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from azure.cosmos.exceptions import CosmosAccessConditionFailedError

import game_usage
from ai_jobs import queue_job_line
from gameplay_service import (
    CosmosRoomRepository, StaleRoomError, execute_end_game, execute_play_again, execute_start_game, handle_player_left_gameplay,
)
from test_composition_length import lobby_room, request
from test_gameplay_integration import FakeSignalROut


class Container:
    """Keeps room documents like Cosmos DB, including the ETag check."""
    def __init__(self, doc):
        self.doc, self.revision, self.fail = {**doc, "_etag": "0"}, 0, False

    def read_item(self, item, partition_key):
        return json.loads(json.dumps(self.doc))

    def replace_item(self, item, body, etag, **_):
        if self.fail or etag != self.doc["_etag"]:
            raise CosmosAccessConditionFailedError(status_code=412)
        self.revision += 1
        self.doc = {**json.loads(json.dumps(body)), "_etag": str(self.revision)}


@pytest.fixture
def game(caplog):
    caplog.set_level("INFO", logger="game_usage")
    code, tokens, memory, chains = lobby_room()
    container = Container(memory.get_room(code))
    rooms = CosmosRoomRepository(container)

    def start(**options):
        version = container.doc["state"]["state_version"]
        return execute_start_game(request(tokens["p1"], {"expected_state_version": version, **options}), code, FakeSignalROut(), rooms, chains)

    def run(action):
        return action(request(tokens["p1"], {}), code, FakeSignalROut(), rooms)

    return code, container, rooms, chains, start, run, lambda: [r.getMessage() for r in caplog.records if r.name == "game_usage"]


def finish(container, rooms, code, **state):
    doc = rooms.get_room(code)
    doc["state"] |= {"status": "finished", "ended_early": False, "abandon_reason": None, **state}
    rooms.save_room(doc)


def test_a_completed_game_has_one_start_and_one_end(game):
    code, container, rooms, _, start, _, lines = game
    assert start(bars=2).status_code == 200
    usage = container.doc["usage"]
    assert re.fullmatch(r"[0-9a-f]{12}", usage["game"])
    players, rounds = len(container.doc["player_order"]), container.doc["state"]["total_rounds"]
    assert rounds >= 3
    assert lines() == [f"game_event event=started game={usage['game']} players={players} mode=player_created bars=2 rounds={rounds}"]
    container.doc["usage"]["started_at"] = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    finish(container, rooms, code)
    rooms.save_room(rooms.get_room(code))  # For example, when the AI results arrive.
    assert len(lines()) == 2
    assert re.fullmatch(rf"game_event event=ended game={usage['game']} outcome=completed duration_s=60\d", lines()[1])
    everything = " ".join(lines())
    assert code not in everything


def test_ended_and_abandoned_games_are_not_completed(game):
    code, container, rooms, chains, start, run, lines = game
    start()
    assert run(execute_end_game).status_code == 200
    assert "outcome=cancelled" in lines()[-1]
    first = container.doc["usage"]["game"]
    assert run(execute_play_again).status_code == 200
    assert "usage" not in container.doc
    for player in container.doc["state"]["players"]:
        player["is_ready"] = True
    assert start().status_code == 200
    assert container.doc["usage"]["game"] != first
    leaver = container.doc["state"]["players"].pop()["player_id"]
    while len(container.doc["state"]["players"]) > 2:
        leaver = container.doc["state"]["players"].pop()["player_id"]
    handle_player_left_gameplay(code, leaver, rooms, chains)
    assert "outcome=abandoned" in lines()[-1] and len(lines()) == 4


def test_nothing_is_logged_when_the_save_fails_or_the_game_is_older_than_this_feature(game):
    code, container, rooms, _, start, _, lines = game
    container.fail = True
    assert start().status_code == 409
    container.fail = False
    assert lines() == [] and "usage" not in container.doc
    finish(container, rooms, code)
    assert lines() == []
    start_doc = rooms.get_room(code)
    start_doc["_etag"] = "old"
    with pytest.raises(StaleRoomError):
        rooms.save_room(start_doc)


def test_a_queue_job_names_the_game_it_worked_for(game):
    code, container, rooms, _, start, _, _ = game
    start()

    class Message:
        dequeue_count, insertion_time = 1, None

        def get_body(self):
            return json.dumps({"job_id": f"aijob:{code}:g1:c", "room_id": code, "job_type": "prompt_matching"}).encode()

    game_usage.reset_current_game()
    assert game_usage.current_game() == "none"
    rooms.get_room(code)
    line = queue_job_line(Message(), "op", "completed", datetime.now(timezone.utc), game_usage.current_game())
    assert line.endswith(f" game={container.doc['usage']['game']}") and code not in line
    game_usage.reset_current_game()
    assert queue_job_line(Message(), "op", "completed", datetime.now(timezone.utc), game_usage.current_game()).endswith(" game=none")
