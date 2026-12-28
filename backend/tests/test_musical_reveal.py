"""Shared reveal timeline, released data, background analysis and its failures."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json

import azure.functions as func
import pytest

from ai_job_service import AIJobService
from ai_jobs import queue_job_line
from ai_service import AIFilteredError, AITimeoutError
from endgame_service import execute_endgame
from evolution_analysis import PromptReflection, EvolutionCommentary
import evolution_service
from evolution_service import JOB_TYPE_MUSICAL_EVOLUTION, schedule_musical_evolution
from game.rotation import get_round_assignments
from game.reveal import build_reveal, current_stage, reveal_deadline, skip_stage
from gameplay_service import execute_play_again, reconcile_room
from pattern_store import StaleChainError
from test_ai_jobs import FakeJobRepo, FakePublisher
from test_gameplay_integration import FakeSignalROut, setup_composing_room
from test_musical_evolution import drum, notes, pattern

START = datetime(2027, 1, 1, tzinfo=timezone.utc)
SECRET = "Prompt 1"


def seconds(stage, first="start_at", last="end_at"):
    return (datetime.fromisoformat(stage[last]) - datetime.fromisoformat(stage[first])).total_seconds()


@pytest.mark.parametrize("tempos", [[120] * 3, [30] * 12, [300] * 4, [30, 300, 95.5], [125] * 6, [47] * 9])
def test_schedule_is_contiguous_plays_whole_bars_and_is_bounded(tempos):
    reveal = build_reveal(tempos, START)
    stages = reveal["stages"]
    assert [stage["kind"] for stage in stages] == ["intro", *["version"] * len(tempos), "finale"]
    assert [stage["version"] for stage in stages[1:-1]] == list(range(1, len(tempos) + 1))
    assert all(before["end_at"] == after["start_at"] for before, after in zip(stages, stages[1:]))
    for stage, tempo in zip(stages[1:], [*tempos, tempos[-1]]):
        bars = seconds(stage, "play_at") / (240 / tempo)
        assert bars == pytest.approx(round(bars), abs=1e-4) and round(bars) >= 1
        assert seconds(stage, "start_at", "play_at") >= 2
        assert seconds(stage, "play_at") >= 8 - 1e-4  # Time to read the commentary.
        assert seconds(stage, "play_at") < (24 if stage["kind"] == "finale" else 16)
    assert (reveal_deadline(reveal) - START).total_seconds() <= 180


def test_typical_three_player_chain_stays_short():
    assert 45 <= (reveal_deadline(build_reveal([120] * 3, START)) - START).total_seconds() <= 60


def test_current_stage_follows_the_clock_only():
    reveal = build_reveal([120, 120], START)
    assert current_stage(reveal, START - timedelta(seconds=5)) == 0
    for index, stage in enumerate(reveal["stages"]):
        assert current_stage(reveal, datetime.fromisoformat(stage["start_at"])) == index
    assert current_stage(reveal, START + timedelta(hours=1)) == 3


def test_skip_keeps_the_length_of_later_stages():
    reveal = build_reveal([120, 90], START)
    now = START + timedelta(seconds=1)
    after = skip_stage(reveal, now)
    assert after["revision"] == 2 and current_stage(after, now) == 1
    assert [seconds(stage) for stage in after["stages"][1:]] == [seconds(stage) for stage in reveal["stages"][1:]]
    assert reveal_deadline(after) < reveal_deadline(reveal)
    assert skip_stage(reveal, reveal_deadline(reveal)) is None


# --- Through the real game services ------------------------------------------------

PATTERNS = [
    pattern(drum("kick", 1, 5, 9, 13)),
    pattern(drum("kick", 1, 5, 9, 13), drum("clap", 5)),
    pattern(drum("clap", 5), notes("bass", (36, 1, 4)), tempo=90),
    pattern(drum("clap", 5), notes("bass", (36, 1, 8)), tempo=90),
]
COMMENTARY = EvolutionCommentary.model_validate({
    "stages": [
        {"version": 1, "summary": "Planted a kick on every beat", "commentary": "P1 plants a kick on every beat.", "musical_change": "Four even kicks.", "evidence": ["v1.start"]},
        {"version": 2, "summary": "Added a clap", "commentary": "P2 adds a clap that answers back.", "musical_change": "A clap joins on the second beat.", "evidence": ["v2.enter.clap"]},
        {"version": 3, "summary": "Removed the kick", "commentary": "P3 removes the kick and takes the scenic route.", "musical_change": "The kick makes way for a bass note.", "evidence": ["v3.exit.kick"]},
        {"version": 4, "summary": "Stretched the bass", "commentary": "P4 holds the bass a little longer. Bold.", "musical_change": "The bass note is stretched.", "evidence": ["v4.length.bass"]},
    ],
    "story": {
        "tagline": "The clap that outlived the kick",
        "turning_point_version": 3, "turning_point": "P3 removes the kick.", "survivor": "Nothing from version 1 is left.",
        "feel": "It feels like a march that sat down.",
        "evidence": ["overall.turning_point"],
    },
})


class FakeAI:
    def __init__(self, result=COMMENTARY):
        self.result, self.calls = result, 0

    def generate_structured(self, prompt, schema, **_options):
        if schema is PromptReflection:
            return schema(prompt_reflection="It relates to the prompt in spirit.")
        assert SECRET not in prompt
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Game:
    """Four players finish composing through the real reconciliation path."""

    def __init__(self, ai=None):
        self.code, self.players, self.tokens, self.rooms, self.chains = setup_composing_room()
        room = self.rooms.get_room(self.code)
        ids = [player["player_id"] for player in self.players]
        rounds = [get_round_assignments(ids, room["initial_assignments"], step, total_rounds=4) for step in range(4)]
        for chain_id in room["chain_ids"]:
            chain = self.chains.get_chain(self.code, chain_id)
            order = [next(player for player in self.players if turn[player["player_id"]] == chain_id) for turn in rounds]
            chain["versions"] = [{
                "version_id": f"{chain_id}_v{step + 1}", "submission_id": f"s{step}", "round": step + 1,
                "player_id": player["player_id"], "player_name": player["name"], "pattern": PATTERNS[step],
                "automatically_generated": False,
            } for step, player in enumerate(order)]
            self.chains.save_chain(chain)
        room["round_index"] = 3
        room["state"]["current_round"] = 4
        room["round_started_at"] = datetime.now(timezone.utc).isoformat()
        self.rooms.save_room(room)
        self.ai = ai or FakeAI()
        self.queue = FakePublisher()
        self.jobs = FakeJobRepo()
        self.service = AIJobService(self.jobs, self.queue, self.rooms, self.chains, ai_service=self.ai)
        reconcile_room(self.code, self.rooms, self.chains)
        assert self.phase == "listening", self.phase

    @property
    def room(self):
        return self.rooms.get_room(self.code)

    @property
    def phase(self):
        return self.room["state"]["status"]

    def call(self, pid="p1", action=None, *, now=None, queue=True, **fields):
        room = self.room
        chain = room["endgame"]["chain_order"][room["endgame"]["chain_index"]]
        body = {"chain_id": chain, "expected_stage": self.phase, **fields} if action else None
        request = func.HttpRequest("POST" if action else "GET", "/endgame", headers={"X-Player-Token": self.tokens[pid]},
                                   body=json.dumps(body).encode() if body else b"")
        response = execute_endgame(request, self.code, FakeSignalROut(), self.rooms, self.chains, action, now=now,
                                   ai_job_service=self.service if queue else None)
        return response.status_code, json.loads(response.get_body())

    def next_phase(self):
        deadline = datetime.fromisoformat(self.room["state"]["round_deadline"])
        reconcile_room(self.code, self.rooms, self.chains, expired_only=True, now=deadline)
        return deadline

    def enter_reveal(self):
        while self.phase != "prompt_reveal":
            started = self.next_phase()
        return started

    @property
    def reveal(self):
        endgame = self.room["endgame"]
        return endgame["tracks"][endgame["chain_order"][endgame["chain_index"]]]["reveal"]

    def at(self, index, after=0.1):
        return datetime.fromisoformat(self.reveal["stages"][index]["start_at"]) + timedelta(seconds=after)

    def work(self):
        """Deliver every waiting message once, including failures."""
        outcomes = []
        for message in list(self.queue.messages):
            try:
                outcomes.append(self.service.process_queue_message(message))
                self.queue.messages.remove(message)
            except Exception as exc:
                outcomes.append(type(exc).__name__)
        return outcomes


@pytest.fixture
def played():
    return Game()


def test_final_round_stores_tempos_and_reveal_uses_them(played):
    started = played.enter_reveal()
    track = played.room["endgame"]["tracks"]["chain_1"]
    assert track["tempos"] == [120, 120, 90, 90]
    assert played.reveal == build_reveal([120, 120, 90, 90], started)
    assert played.room["state"]["round_deadline"] == played.reveal["stages"][-1]["end_at"]


def test_each_stage_releases_only_its_own_music_to_everyone(played):
    played.enter_reveal()
    for index in range(5):
        now = played.at(index)
        states = [played.call(pid, now=now)[1] for pid in ("p1", "p2", "p3", "p4")]
        assert all(state["reveal"] == states[0]["reveal"] and state["chain"] == states[0]["chain"] for state in states)
        state = states[0]
        assert state["reveal"]["stage_index"] == index
        assert [version["round"] for version in state["chain"]["versions"]] == list(range(1, index + 1))
        text = json.dumps(state)
        assert SECRET not in text and "original_prompt" not in state["chain"] and "evolution" not in state["chain"]
        assert state["ai_evaluation"] is None
        assert "chain_1_v5" not in text and f"chain_1_v{index + 1}" not in text
    finale = played.call(now=played.at(5))[1]
    assert finale["chain"]["original_prompt"] == SECRET
    assert finale["chain"]["evolution"]["story"]["origins"] == [
        {"instrument": "clap", "pitch": None, "start": 4, "version": 2},
        {"instrument": "bass", "pitch": 36, "start": 0, "version": 3},
    ]


def test_contributors_and_schedule_are_known_from_the_start_without_music(played):
    played.enter_reveal()
    state = played.call(now=played.at(0))[1]
    versions = [stage for stage in state["reveal"]["stages"] if stage["kind"] == "version"]
    saved = played.chains.get_chain(played.code, "chain_1")["versions"]
    assert [stage["player_name"] for stage in versions] == [version["player_name"] for version in saved]
    assert state["chain"]["versions"] == []
    assert "clap joins" not in json.dumps(state)


def test_late_joiner_gets_the_current_stage_and_all_earlier_music(played):
    played.enter_reveal()
    state = played.call("p4", now=played.at(3, after=3))[1]
    assert state["reveal"]["stage_index"] == 3 and len(state["chain"]["versions"]) == 3


def test_host_next_is_idempotent_and_cannot_skip_two_stages(played):
    played.enter_reveal()
    now = played.at(0, after=1)
    assert played.call("p2", "reveal_next", reveal_index=0, now=now)[0] == 403
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: played.call("p1", "reveal_next", reveal_index=0, now=now), range(4)))
    assert {status for status, _ in results} == {200}
    assert played.reveal["revision"] == 2
    assert played.call(now=now)[1]["reveal"]["stage_index"] == 1
    assert played.call("p1", "reveal_next", now=now)[0] == 422
    assert played.phase == "prompt_reveal"


def test_next_on_the_finale_and_skip_go_to_voting_once(played):
    played.enter_reveal()
    now = played.at(5, after=1)
    assert played.call("p1", "reveal_next", reveal_index=5, now=now)[1]["stage"] == "voting"

    other = Game()
    other.enter_reveal()
    now = other.at(1)
    assert other.call("p3", "reveal_skip", now=now)[0] == 403
    state = other.call("p1", "reveal_skip", now=now)[1]
    assert state["stage"] == "voting" and len(state["chain"]["versions"]) == 4
    version = state["room"]["state_version"]
    again = other.call("p1", "reveal_skip", expected_stage="prompt_reveal", now=now)[1]
    assert again["stage"] == "voting" and again["room"]["state_version"] == version


def test_reveal_commands_are_rejected_in_other_stages(played):
    assert played.call("p1", "reveal_skip")[0] == 409


def test_timer_and_host_cannot_both_leave_the_reveal(played):
    played.enter_reveal()
    deadline = reveal_deadline(played.reveal)
    actions = [
        lambda: played.call("p1", "reveal_skip", now=deadline),
        lambda: reconcile_room(played.code, played.rooms, played.chains, expired_only=True, now=deadline),
        lambda: played.call("p2", now=deadline),
    ]
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda action: action(), actions))
    assert played.phase == "voting" and played.room["endgame"]["chain_index"] == 0


def test_ending_without_tempos_keeps_the_previous_fixed_reveal(played):
    room = played.room
    for track in room["endgame"]["tracks"].values():
        track.pop("tempos")
    played.rooms.save_room(room)
    started = played.enter_reveal()
    state = played.call(now=started + timedelta(seconds=1))[1]
    assert "reveal" not in state and len(state["chain"]["versions"]) == 4
    assert state["chain"]["original_prompt"] == SECRET
    assert datetime.fromisoformat(state["room"]["round_deadline"]) == started + timedelta(seconds=20)


def test_real_stage_length_is_available_for_the_countdown(played):
    state = played.call()[1]["room"]
    length = datetime.fromisoformat(state["round_deadline"]) - datetime.fromisoformat(state["round_started_at"])
    assert length == timedelta(seconds=45)


# --- Background analysis -----------------------------------------------------------

def test_one_job_per_chain_however_many_players_poll(played):
    version = played.room["state"]["state_version"]
    for pid in ("p1", "p2", "p3", "p4") * 3:
        played.call(pid)
    assert len(played.queue.messages) == 4 == len(played.jobs.docs)
    assert played.room["state"]["state_version"] == version
    assert all(SECRET not in message and "Earl" not in message for message in played.queue.messages)
    assert played.work() == ["completed"] * 4
    assert played.ai.calls == 4


def test_duplicate_and_repeated_delivery_make_no_second_call(played):
    played.call()
    message = played.queue.messages[0]
    assert played.service.process_queue_message(message) == "completed"
    assert played.service.process_queue_message(message) == "already_terminal"
    # Even a job record that is lost and created again finds the saved result.
    played.jobs.docs.clear()
    room = played.room
    room["endgame"].pop("evolution")
    played.rooms.save_room(room)
    played.call()
    played.queue.messages = played.queue.messages[-4:]
    played.work()
    assert played.ai.calls == 4


def test_ready_commentary_is_revealed_stage_by_stage_with_names(played):
    played.call()
    played.work()
    played.enter_reveal()
    started = datetime.now(timezone.utc)
    assert played.at(1) > started
    first = played.call(now=played.at(1))[1]["chain"]["versions"]
    names = [version["player_name"] for version in played.chains.get_chain(played.code, "chain_1")["versions"]]
    assert first[0]["evolution"]["source"] == "ai"
    assert first[0]["evolution"]["commentary"] == f"{names[0]} plants a kick on every beat."
    assert "scenic" not in json.dumps(first)
    finale = played.call(now=played.at(5))[1]["chain"]["evolution"]
    assert finale["status"] == "ready" and finale["story"]["source"] == "ai"
    assert finale["story"]["turning_point"] == f"{names[2]} removes the kick."
    versions = played.call(now=played.at(5))[1]["chain"]["versions"]
    assert [version["evolution"]["summary"] for version in versions] == [
        "Planted a kick on every beat", "Added a clap", "Removed the kick", "Stretched the bass"]


def test_late_commentary_waits_for_a_shared_boundary(played):
    played.call()
    played.enter_reveal()
    played.work()
    chain = played.chains.get_chain(played.code, "chain_1")
    # Finished in the middle of stage 2: stage 2 keeps its line, stage 3 uses the AI line.
    chain["evolution"]["completed_at"] = played.at(2, after=1).isoformat()
    played.chains.save_chain(chain)
    assert [version["evolution"]["source"] for version in played.call(now=played.at(2, after=5))[1]["chain"]["versions"]] == ["measured"] * 2
    assert [version["evolution"]["source"] for version in played.call(now=played.at(3))[1]["chain"]["versions"]] == ["measured", "measured", "ai"]
    # Less than two seconds before a boundary, some players might not have seen it yet.
    chain = played.chains.get_chain(played.code, "chain_1")
    chain["evolution"]["completed_at"] = played.at(3, after=-1).isoformat()
    played.chains.save_chain(chain)
    assert played.call(now=played.at(3))[1]["chain"]["versions"][2]["evolution"]["source"] == "measured"


def test_commentary_that_misses_voting_appears_in_the_results(played):
    played.call()
    played.enter_reveal()
    played.call("p1", "reveal_skip")
    state = played.call(queue=False)[1]
    assert state["stage"] == "voting" and state["chain"]["evolution"]["status"] == "pending"
    played.work()
    state = played.call(queue=False)[1]
    assert state["chain"]["evolution"]["story"]["source"] == "measured"
    while played.phase != "finished":
        played.next_phase()
    results = played.call(queue=False)[1]
    assert [chain["evolution"]["story"]["source"] for chain in results["chains"]] == ["ai"] * 4
    assert "completed_at" not in json.dumps(results["chains"]) and "evidence" not in json.dumps(results["chains"])


@pytest.mark.parametrize("error, reason", [(AIFilteredError("x"), "filtered"), (ValueError("x"), None)])
def test_permanent_failures_use_measured_commentary(error, reason, caplog):
    game = Game(FakeAI(error))
    game.call()
    game.work()
    chain = game.chains.get_chain(game.code, "chain_1")
    assert chain["evolution"]["status"] == "fallback" and chain["evolution"]["stages"] == {}
    game.enter_reveal()
    state = game.call(now=game.at(5))[1]
    assert state["chain"]["evolution"]["status"] == "fallback"
    assert state["chain"]["evolution"]["story"]["tagline"]
    assert all(version["evolution"]["commentary"] for version in state["chain"]["versions"])
    assert "ai_fallback feature=musical_evolution" in caplog.text
    for private in (SECRET, "Earl", "kick"):
        assert private not in caplog.text


def test_outage_retries_are_bounded_and_then_settle():
    game = Game(FakeAI(AITimeoutError("slow")))
    game.call()
    del game.queue.messages[1:]
    assert game.work() == ["AITimeoutError"]
    assert "evolution" not in game.chains.get_chain(game.code, "chain_1")
    assert game.work() == ["AITimeoutError"]
    assert game.work() == ["completed"]
    assert game.ai.calls == 3
    assert game.chains.get_chain(game.code, "chain_1")["evolution"]["status"] == "fallback"


def test_poison_message_settles_the_chain(played):
    played.call()
    assert played.service.handle_poison_message(played.queue.messages[0]) == "poisoned"
    assert played.chains.get_chain(played.code, "chain_1")["evolution"]["status"] == "fallback"
    assert played.ai.calls == 0


def test_result_for_changed_history_or_an_old_game_is_discarded(played):
    played.call()
    chain = played.chains.get_chain(played.code, "chain_1")
    chain["versions"][0]["pattern"] = pattern(drum("tom", 1))
    played.chains.save_chain(chain)
    played.service.process_queue_message(played.queue.messages[0])
    assert "evolution" not in played.chains.get_chain(played.code, "chain_1")
    while played.phase != "finished":
        played.next_phase()
    request = func.HttpRequest("POST", "/play-again", headers={"X-Player-Token": played.tokens["p1"]}, body=b"{}")
    assert execute_play_again(request, played.code, FakeSignalROut(), played.rooms).status_code == 200
    played.service.process_queue_message(played.queue.messages[1])
    assert "evolution" not in played.chains.get_chain(played.code, "chain_2")
    assert played.ai.calls == 0


def test_partial_answers_mix_with_measured_lines(caplog):
    output = COMMENTARY.model_copy(deep=True)
    output.stages[1].commentary = "P2 adds a saxophone solo."
    game = Game(FakeAI(output))
    game.call()
    game.work()
    game.enter_reveal()
    versions = game.call(now=game.at(5))[1]["chain"]["versions"]
    assert [version["evolution"]["source"] for version in versions] == ["ai", "measured", "ai", "ai"]
    assert "reason=partial_output" in caplog.text


def test_busy_chain_document_is_retried_by_the_queue(played, monkeypatch):
    played.call()
    monkeypatch.setattr(played.chains, "save_chain", lambda _doc: (_ for _ in ()).throw(StaleChainError("busy")))
    assert played.work()[0] == "AIJobRetryableError"


def test_game_works_without_a_queue(played):
    played.enter_reveal()
    state = played.call(now=played.at(5), queue=False)[1]
    assert state["chain"]["evolution"]["status"] == "fallback"
    assert all(version["evolution"]["source"] == "measured" for version in state["chain"]["versions"])


def test_scheduling_failure_does_not_block_the_game(played, monkeypatch):
    monkeypatch.setattr(played.service, "enqueue_job", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert played.call()[0] == 200


def test_nothing_is_scheduled_before_composing_ends():
    code, _, _, rooms, chains = setup_composing_room()
    assert schedule_musical_evolution(None, code, rooms, chains) == 0


def test_only_one_instance_claims_the_work(played):
    room = played.room
    results = [schedule_musical_evolution(played.service, played.code, played.rooms, played.chains, room_doc=room) for _ in range(2)]
    assert results == [4, 0]


def test_result_document_contains_no_request_or_reasoning(played):
    played.call()
    played.work()
    job = next(doc for doc in played.jobs.docs.values() if doc["job_type"] == JOB_TYPE_MUSICAL_EVOLUTION)
    assert job["result"] == {"status": "ready", "calls": 2}
    assert set(played.chains.get_chain(played.code, "chain_1")["evolution"]) == {
        "schema_version", "analysis_version", "revision", "completed_at", "status", "stages", "story",
    }
    assert evolution_service.ANALYSIS_VERSION in job["id"]


def test_queue_log_line_has_the_agreed_fields_and_no_room_code():
    class Message:
        dequeue_count, insertion_time = 2, START

        def get_body(self):
            return json.dumps({"job_id": "aijob:K7QX:g1:c", "room_id": "K7QX", "job_type": "musical_evolution"}).encode()

    line = queue_job_line(Message(), "9cef687e-09dc-471e-bfd8-cf70e5dfcf23", "completed", START + timedelta(seconds=1.2))
    assert line.startswith(
        "queue_job job_type=musical_evolution job_id=9cef687e-09dc-471e-bfd8-cf70e5dfcf23 outcome=succeeded attempt=2 queue_ms=1200 duration_ms=")
    assert "K7QX" not in line
    Message.get_body = lambda self: b"K7QX not json"
    assert "job_type=invalid" in queue_job_line(Message(), "x", "invalid_message", START)
