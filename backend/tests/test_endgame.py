"""Privacy, atomic submissions, deadlines, rankings and a complete multiplayer ending."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from threading import Barrier

import azure.functions as func
import pytest

from endgame_service import execute_endgame
from game.ending import begin_ending, calculate_results
from game.state import GamePhase
from gameplay_service import apply_game_state_to_room_doc, room_doc_to_game_state, reconcile_room, execute_reveal
from pattern_store import record_pattern_submission
from models import SubmitPatternRequest
from test_gameplay_integration import setup_composing_room, FakeSignalROut
from ending_helpers import finish_by_deadlines


@pytest.fixture
def ending():
    code, players, tokens, rooms, chains = setup_composing_room()
    pattern = {'tempo': 125, 'tracks': [{'instrument': 'kick', 'steps': [True, False] * 8}]}
    for cid in rooms.get_room(code)['chain_ids']:
        for index, player in enumerate(players):
            record_pattern_submission(chains, code, player['player_id'], player['name'], SubmitPatternRequest(
                chain_id=cid, expected_round=index + 1, submission_id=f'{cid}-{index}', pattern=pattern))
    doc = rooms.get_room(code)
    game = room_doc_to_game_state(doc)
    game.round_index = 3
    begin_ending(game)
    rooms.save_room(apply_game_state_to_room_doc(doc, game))
    return code, players, tokens, rooms, chains


def call(ending, pid='p1', action=None, *, chain='chain_1', stage=None, token=None, now=None, **fields):
    code, _, tokens, rooms, chains = ending
    phase = stage or rooms.get_room(code)['state']['status']
    body = {'chain_id': chain, 'expected_stage': phase, **fields} if action else None
    req = func.HttpRequest(method='POST' if action else 'GET', url='/endgame',
                          headers={'X-Player-Token': token if token is not None else tokens[pid]},
                          body=json.dumps(body).encode() if body else b'')
    out = FakeSignalROut()
    response = execute_endgame(req, code, out, rooms, chains, action, now=now)
    return response.status_code, json.loads(response.get_body()), out.payloads


def expire_stage(ending):
    code, _, _, rooms, chains = ending
    doc = rooms.get_room(code)
    # Save an expired timestamp so subsequent real-time requests also see an expired stage.
    doc['state']['round_deadline'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    rooms.save_room(doc)
    return reconcile_room(code, rooms, chains, expired_only=True)


def test_concurrent_votes_and_last_ratings_preserve_every_submission(ending):
    enter_voting(ending)
    with ThreadPoolExecutor(max_workers=4) as pool:
        votes = list(pool.map(lambda pid: call(ending, pid, 'favourite', stage='voting',
            target_player_id='p3' if pid == 'p2' else 'p2'), ('p1', 'p2', 'p3', 'p4')))
    assert all(vote[0] == 200 for vote in votes)
    with ThreadPoolExecutor(max_workers=4) as pool:
        ratings = list(pool.map(lambda pid: call(ending, pid, 'rating', stage='voting', rating=4), ('p1', 'p2', 'p3', 'p4')))
    assert all(rating[0] == 200 for rating in ratings)
    doc = ending[3].get_room(ending[0])
    track = doc['endgame']['tracks']['chain_1']
    assert len(track['favourites']) == len(track['ratings']) == 4
    assert doc['endgame']['chain_index'] == 1
    assert doc['state']['status'] == 'listening'
    assert sum(bool(item[2]) and item[1]['chain_index'] == 1 for item in ratings) == 1


def test_late_guesses_are_rejected_and_timer_transition_is_idempotent(ending):
    enter_guessing(ending)
    doc = ending[3].get_room(ending[0])
    doc['state']['round_deadline'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    ending[3].save_room(doc)
    assert call(ending, 'p2', 'guess', stage='guessing', text='Too late')[0] == 409
    code, _, _, rooms, chains = ending
    first, events = reconcile_room(code, rooms, chains, expired_only=True)
    again, duplicate = reconcile_room(code, rooms, chains, expired_only=True)
    assert first.status == 'guess_reveal' and events and not duplicate
    assert again.state_version == first.state_version
    assert rooms.get_room(code)['endgame']['tracks']['chain_1']['guesses'] == {}


def enter_guessing(ending):
    assert call(ending, action='advance')[0] == 200


def enter_voting(ending, guesses=('Alien party', 'Haunted disco')):
    enter_guessing(ending)
    for pid, guess in zip(('p2', 'p3'), guesses):
        assert call(ending, pid, 'guess', text=guess)[0] == 200
    if len(guesses) < 2:
        expire_stage(ending)
    expire_stage(ending)
    expire_stage(ending)
    assert call(ending)[1]['stage'] == 'voting'


def test_listening_projection_and_stable_order(ending):
    code, _, _, rooms, chains = ending
    status, state, _ = call(ending)
    assert status == 200 and state['stage'] == 'listening'
    assert state['chain_index'] == 0 and state['chain_count'] == 4
    assert set(state['chain']) == {'chain_id', 'pattern'}
    assert rooms.get_room(code)['endgame']['chain_order'] == ['chain_1', 'chain_2', 'chain_3', 'chain_4']
    assert state['chain']['pattern'] == chains.get_chain(code, 'chain_1')['versions'][-1]['pattern']
    assert 'Prompt 1' not in json.dumps(state)
    assert not {'guesses', 'results', 'favourite_targets'} & state.keys()
    assert not {'token_hashes', 'endgame'} & state['room'].keys()


def test_private_guesses_exclude_owner_and_first_assignee_and_restore(ending):
    enter_guessing(ending)
    for player in ('p1', 'p4'):
        _, known, _ = call(ending, player)
        assert known['chain']['known_prompt'] == 'Prompt 1'
    assert call(ending, 'p1', 'guess', text='Owner knows')[0] == 403
    assert call(ending, 'p4', 'guess', text='First round knows')[0] == 403
    assert call(ending, 'p2', 'guess', text='  Alien party  ')[0] == 200
    status, own, _ = call(ending, 'p2')
    assert own['my_guess'] == 'Alien party'
    assert own['guess_progress'] == {'submitted': 1, 'eligible': 2}
    assert 'guesses' not in own and 'original_prompt' not in own['chain']
    assert 'known_prompt' not in own['chain']
    _, other, _ = call(ending, 'p3')
    assert other['my_guess'] is None and 'Alien party' not in json.dumps(other)
    version = own['room']['state_version']
    assert call(ending, 'p2', 'guess', text='Alien party')[1]['room']['state_version'] == version
    assert call(ending, 'p2', 'guess', text='Changed')[0] == 409
    _, revealed, events = call(ending, 'p3', 'guess', text='Haunted disco')
    assert revealed['stage'] == 'guess_reveal'
    assert revealed['guesses'] == [{'player_id': 'p2', 'text': 'Alien party'}, {'player_id': 'p3', 'text': 'Haunted disco'}]
    assert 'original_prompt' not in revealed['chain']
    assert 'Alien party' not in json.dumps(events) and 'Prompt 1' not in json.dumps(events)
    assert call(ending, 'p2', 'guess', stage='guessing', text='Alien party')[0] == 200


@pytest.mark.parametrize('text', ['', '   ', 'x' * 501, 42, None])
def test_invalid_guesses_rejected(ending, text):
    enter_guessing(ending)
    assert call(ending, 'p2', 'guess', text=text)[0] == 422


def test_prompt_reveal_only_after_server_delay_and_playable_history(ending):
    enter_guessing(ending)
    for pid in ('p2', 'p3'):
        call(ending, pid, 'guess', text=f'{pid} theory')
    assert call(ending, action='advance')[0] == 409
    assert call(ending)[1]['stage'] == 'guess_reveal'
    expire_stage(ending)
    _, state, _ = call(ending)
    assert state['stage'] == 'prompt_reveal'
    assert state['chain']['original_prompt'] == 'Prompt 1'
    assert state['chain']['prompt_creator_id'] == 'p1'
    assert [v['player_id'] for v in state['chain']['versions']] == ['p1', 'p2', 'p3', 'p4']
    assert all('pattern' in v and 'submission_id' not in v for v in state['chain']['versions'])
    assert call(ending, 'p1', 'rating', rating=5)[0] == 409
    assert 'results' not in state


def test_host_control_is_authorized_idempotent_and_room_scoped(ending):
    assert call(ending, 'p2', 'advance')[0] == 403
    assert call(ending, token='other-room-token')[0] == 401
    assert call(ending, token='')[0] == 401
    assert call(ending, action='guess', chain='another-room-chain', text='Bad')[0] == 409
    first = call(ending, action='play')[1]
    assert first['playback_started_at']
    again = call(ending, action='play')[1]
    assert again['playback_started_at'] == first['playback_started_at']
    assert again['room']['state_version'] == first['room']['state_version']
    one = call(ending, action='advance', stage='listening')[1]
    two = call(ending, action='advance', stage='listening')[1]
    assert one['stage'] == two['stage'] == 'guessing'
    assert one['room']['state_version'] == two['room']['state_version']


def test_independent_votes_restore_hide_totals_and_advance_once(ending):
    enter_voting(ending)
    assert call(ending, 'p2', 'favourite', target_player_id='p2')[0] == 422
    assert call(ending, 'p1', 'favourite', target_player_id='outsider')[0] == 422
    assert call(ending, 'p1', 'favourite', target_player_id='p4')[0] == 422
    for pid in ('p1', 'p2', 'p3', 'p4'):
        target = 'p3' if pid == 'p2' else 'p2'
        assert call(ending, pid, 'favourite', target_player_id=target)[0] == 200
        _, own, _ = call(ending, pid)
        assert own['my_favourite'] == target and own['my_rating'] is None
        assert own['stage'] == 'voting' and 'results' not in own
        assert all(set(guess) == {'player_id', 'text'} for guess in own['guesses'])
    assert call(ending, 'p1', 'favourite', target_player_id='p3')[0] == 409
    for pid in ('p1', 'p2', 'p3'):
        assert call(ending, pid, 'rating', rating=4)[0] == 200
        assert call(ending, pid, 'rating', rating=4)[0] == 200
        assert call(ending, pid, 'rating', rating=5)[0] == 409
    _, next_state, _ = call(ending, 'p4', 'rating', rating=5)
    assert next_state['stage'] == 'listening' and next_state['chain_index'] == 1
    assert next_state['chain']['chain_id'] == 'chain_2'
    assert 'guesses' not in next_state and 'original_prompt' not in next_state['chain']
    assert call(ending, 'p4', 'rating', stage='voting', rating=5)[1]['chain_index'] == 1


@pytest.mark.parametrize('rating', [0, 6, -1, 2.5, True, '5', None])
def test_invalid_ratings_rejected(ending, rating):
    enter_voting(ending)
    assert call(ending, 'p1', 'rating', rating=rating)[0] == 422


def test_no_alternative_guess_does_not_block_completion(ending):
    enter_voting(ending, guesses=('Only guess',))
    _, state, _ = call(ending, 'p2')
    assert state['favourite_targets'] == []
    assert state['voting_progress']['favourites'] == {'submitted': 0, 'eligible': 3}
    for pid in ('p1', 'p3', 'p4'):
        assert call(ending, pid, 'favourite', target_player_id='p2')[0] == 200
    for pid in ('p1', 'p2', 'p3', 'p4'):
        assert call(ending, pid, 'rating', rating=3)[0] == 200
    assert call(ending)[1]['chain_index'] == 1


def test_parallel_submissions_retry_etags_without_lost_guesses_or_transitions(ending):
    enter_guessing(ending)
    rooms = ending[3]
    original = rooms.get_room
    barrier = Barrier(2)
    reads = set()

    def racing_get(code):
        from threading import get_ident
        doc = original(code)
        tid = get_ident()
        if tid not in reads:
            reads.add(tid)
            barrier.wait(timeout=5)
        return doc

    # Supply stage explicitly to ensure the barrier synchronizes service reads.
    rooms.get_room = racing_get
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda pid: call(ending, pid, 'guess', stage='guessing', text=f'{pid} guess'), ('p2', 'p3')))
    rooms.get_room = original
    assert all(result[0] == 200 for result in results)
    stored = rooms.get_room(ending[0])
    assert stored['endgame']['tracks']['chain_1']['guesses'] == {'p2': 'p2 guess', 'p3': 'p3 guess'}
    assert stored['state']['status'] == 'guess_reveal'
    assert sum(any(event['arguments'][0]['status'] == 'guess_reveal' for batch in result[2] for event in batch) for result in results) == 1


def test_deadlines_finish_all_missing_voters_without_ai_and_reveal_stays_locked(ending):
    code, _, tokens, rooms, chains = ending
    req = func.HttpRequest(method='GET', url='/reveal', body=b'', headers={'X-Player-Token': tokens['p1']})
    assert execute_reveal(req, code, rooms, chains).status_code == 409
    visited = finish_by_deadlines(code, rooms, chains)
    assert len(visited) == 20
    _, final, _ = call(ending)
    assert final['stage'] == 'finished'
    assert final['ai_evaluation'] is None
    assert final['results']['ai_evaluation']['status'] == 'not_requested'
    assert final['results']['ai_evaluation']['winner_ids'] == []
    assert all(row['average'] is None and row['rating_count'] == 0 and row['rank'] is None for row in final['results']['best_tracks'])
    assert execute_reveal(req, code, rooms, chains).status_code == 200
    repeated = call(ending)[1]
    for field in ('server_received_at', 'server_time'):
        assert datetime.fromisoformat(repeated[field]) >= datetime.fromisoformat(final[field])
    assert {k: v for k, v in repeated.items() if k not in {'server_received_at', 'server_time'}} == {
        k: v for k, v in final.items() if k not in {'server_received_at', 'server_time'}}


def test_exact_unrounded_averages_joint_ranks_and_real_fan_totals(ending):
    game = room_doc_to_game_state(ending[3].get_room(ending[0]))
    tracks = game.endgame['tracks']
    tracks['chain_1']['ratings'] = {'p1': 4, 'p2': 5, 'p3': 5}
    tracks['chain_2']['ratings'] = {'p1': 5, 'p2': 4, 'p3': 5}
    tracks['chain_3']['ratings'] = {'p1': 5}
    tracks['chain_1']['guesses'] = {'p2': 'Aliens', 'p3': 'Ghosts'}
    tracks['chain_1']['favourites'] = {'p1': 'p2', 'p2': 'p3', 'p3': 'p2'}
    results = calculate_results(game)
    best = results['best_tracks']
    assert [row['rank'] for row in best] == [1, 2, 2, None]
    assert [row['chain_id'] for row in best] == ['chain_3', 'chain_1', 'chain_2', 'chain_4']
    assert best[1]['average'] == 14 / 3 and best[3]['average'] is None
    fans = results['fan_favourites']
    assert [(row['player_id'], row['votes'], row['rank']) for row in fans] == [('p2', 2, 1), ('p3', 1, 2), ('p1', 0, 3), ('p4', 0, 3)]
    assert fans[0]['most_popular_guess'] == {'chain_id': 'chain_1', 'text': 'Aliens', 'votes': 2}


def test_complete_authenticated_four_player_ending_with_real_submissions(ending):
    for index in range(4):
        chain = f'chain_{index + 1}'
        _, initial, _ = call(ending)
        assert initial['chain_index'] == index and initial['stage'] == 'listening'
        assert call(ending, action='advance', chain=chain)[0] == 200
        for player in ending[1]:
            pid = player['player_id']
            if call(ending, pid)[1]['can_guess']:
                assert call(ending, pid, 'guess', chain=chain, text=f'{pid} theory for track {index}')[0] == 200
        assert call(ending)[1]['stage'] == 'guess_reveal'
        expire_stage(ending)
        assert call(ending)[1]['chain']['original_prompt'] == f'Prompt {index + 1}'
        expire_stage(ending)
        for player in ending[1]:
            pid = player['player_id']
            _, state, _ = call(ending, pid)
            targets = state['favourite_targets']
            if targets:
                assert call(ending, pid, 'favourite', chain=chain, target_player_id=targets[0])[0] == 200
            assert call(ending, pid, 'rating', chain=chain, rating=index + 2 if index < 3 else 5)[0] == 200
    _, final, _ = call(ending)
    assert final['stage'] == 'finished' and len(final['chains']) == 4
    assert [row['average'] for row in final['results']['best_tracks']] == [5, 4, 3, 2]
    assert sum(row['votes'] for row in final['results']['fan_favourites']) == 16
    stored = ending[3].get_room(ending[0])['endgame']['results']
    assert stored['best_tracks'] == final['results']['best_tracks']
    assert stored['fan_favourites'] == final['results']['fan_favourites']
    # Human awards are persisted at completion; AI is projected from current
    # validated records so later results do not require recalculating votes.
    assert stored['ai_evaluation'] is None
    assert final['results']['ai_evaluation']['status'] == 'not_requested'
