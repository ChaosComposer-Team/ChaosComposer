from datetime import datetime, timedelta, timezone

from game.ending import PLAYBACK_LEAD_SECONDS, STAGE_SECONDS
from test_endgame import ending, call, enter_voting  # noqa: F401 -- shared fixture


def test_four_players_receive_one_auto_timeline_and_private_safe_metadata(ending):
    states = [call(ending, pid)[1] for pid in ('p1', 'p2', 'p3', 'p4')]
    assert len({state['playback_started_at'] for state in states}) == 1
    assert {state['match_id'] for state in states} == {f'{ending[0]}:g1'}
    start = datetime.fromisoformat(states[0]['playback_started_at'])
    deadline = datetime.fromisoformat(states[0]['room']['round_deadline'])
    assert deadline - start == timedelta(seconds=45 - PLAYBACK_LEAD_SECONDS)
    for state in states:
        assert datetime.fromisoformat(state['server_time']) >= datetime.fromisoformat(state['server_received_at'])
        assert 'original_prompt' not in state['chain'] and 'guesses' not in state


def test_duplicate_play_cannot_restart_or_extend_listening(ending):
    before = call(ending)[1]
    for _ in range(3):
        after = call(ending, action='play')[1]
        assert after['playback_started_at'] == before['playback_started_at']
        assert after['room']['round_deadline'] == before['room']['round_deadline']
        assert after['room']['state_version'] == before['room']['state_version']
    assert call(ending, 'p2', 'play')[0] == 403


def test_next_chain_has_new_occurrence_and_unchanged_stage_duration(ending):
    first = call(ending)[1]
    enter_voting(ending)
    for pid in ('p1', 'p2', 'p3', 'p4'):
        call(ending, pid, 'favourite', target_player_id='p3' if pid == 'p2' else 'p2')
        call(ending, pid, 'rating', rating=4)
    second = call(ending)[1]
    assert second['chain']['chain_id'] == 'chain_2'
    assert second['playback_started_at'] != first['playback_started_at']
    assert second['match_id'] == first['match_id']
    assert STAGE_SECONDS[next(phase for phase in STAGE_SECONDS if phase.value == 'listening')] == 45
