"""Drive every end-game phase through real server deadline reconciliation."""
from datetime import datetime, timedelta
from gameplay_service import reconcile_room


def finish_by_deadlines(code, rooms, chains):
    visited = []
    for _ in range(40):
        doc = rooms.get_room(code)
        if doc['state']['status'] == 'finished':
            return visited
        visited.append((doc['endgame']['chain_index'], doc['state']['status']))
        deadline = datetime.fromisoformat(doc['state']['round_deadline'])
        reconcile_room(code, rooms, chains, expired_only=True, now=deadline + timedelta(milliseconds=1))
    raise AssertionError('End-game failed to finish within 40 transitions')
