import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from models import SubmitPatternRequest, parse_musical_pattern

FIXTURE = Path(__file__).parents[1] / "schemas" / "sample_pattern_v2.json"


def example():
    return json.loads(FIXTURE.read_text())


def test_v2_round_trip_and_submission():
    pattern = example()
    assert parse_musical_pattern(pattern).model_dump() == pattern
    request = SubmitPatternRequest(chain_id="chain", expected_round=1, submission_id="id", pattern=pattern)
    assert request.model_dump()["pattern"] == pattern


@pytest.mark.parametrize("change", [
    lambda p: p["tracks"][1]["notes"][0].update(pitch=128),
    lambda p: p["tracks"][1]["notes"][0].update(duration=17),
    lambda p: p["tracks"][1]["notes"].append(p["tracks"][1]["notes"][0]),
    lambda p: p["tracks"][1]["steps"].__setitem__(0, False),
    lambda p: p["tracks"][0]["notes"].append({"pitch": 60, "start": 0, "duration": 1}),
])
def test_invalid_v2_notes(change):
    pattern = example()
    change(pattern)
    with pytest.raises(ValidationError):
        parse_musical_pattern(pattern)


def test_v2_history_is_persisted_and_passed_to_next_player():
    from pattern_store import (InMemoryChainRepository, create_chain_document,
                               record_pattern_submission, get_chain_assignment_for_round, get_session_reveal)
    repo = InMemoryChainRepository()
    create_chain_document(repo, "ROOM", "chain", "original prompt")
    pattern = example()
    for round_number in (1, 2):
        request = SubmitPatternRequest(chain_id="chain", expected_round=round_number,
                                       submission_id=str(round_number), pattern=pattern)
        record_pattern_submission(repo, "ROOM", "player", "Player", request)
        if round_number == 1:
            assert get_chain_assignment_for_round(repo, "ROOM", "chain", 2).pattern.model_dump() == pattern
    assert get_session_reveal(repo, "ROOM").chains[0].stages[1].pattern.model_dump() == pattern
