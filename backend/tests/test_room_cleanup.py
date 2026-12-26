from datetime import datetime, timedelta, timezone

import pytest

from room_cleanup import (
    CleanupLimits, RoomChangedError, cleanup_enabled, cleanup_once, idle_limit, is_room_expired,
)

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
LIMITS = CleanupLimits(lobby_idle=timedelta(minutes=30), in_progress_idle=timedelta(hours=2),
                       finished_retention=timedelta(hours=72))


def ts(age: timedelta) -> int:
    return int((NOW - age).timestamp())


def room(status: str, age: timedelta | None) -> dict:
    doc = {"id": "room", "state": {"status": status}}
    if age is not None:
        doc["_ts"] = ts(age)
    return doc


@pytest.mark.parametrize("status,age,expected", [
    ("lobby", timedelta(minutes=10), False),
    ("lobby", timedelta(minutes=45), True),
    ("composing", timedelta(minutes=90), False),
    ("composing", timedelta(hours=3), True),
    ("voting", timedelta(hours=3), True),
    ("finished", timedelta(hours=24), False),
    ("finished", timedelta(days=4), True),
])
def test_expiry_by_status_and_idle_time(status, age, expected):
    assert is_room_expired(room(status, age), NOW, LIMITS) is expected


def test_room_without_timestamp_is_never_expired():
    assert is_room_expired(room("lobby", None), NOW, LIMITS) is False


def test_unknown_status_is_treated_as_in_progress():
    assert idle_limit("some_new_phase", LIMITS) == LIMITS.in_progress_idle


def test_limits_default_when_settings_missing_or_invalid():
    assert CleanupLimits.from_env({}) == CleanupLimits()
    assert CleanupLimits.from_env({"ROOM_LOBBY_IDLE_MINUTES": "abc", "ROOM_FINISHED_RETENTION_HOURS": "-5"}) == CleanupLimits()


def test_limits_read_from_settings():
    limits = CleanupLimits.from_env({"ROOM_LOBBY_IDLE_MINUTES": "1", "ROOM_IN_PROGRESS_IDLE_MINUTES": "5",
                                     "ROOM_FINISHED_RETENTION_HOURS": "0.5"})
    assert limits.lobby_idle == timedelta(minutes=1)
    assert limits.in_progress_idle == timedelta(minutes=5)
    assert limits.finished_retention == timedelta(hours=0.5)


@pytest.mark.parametrize("value,expected", [(None, True), ("false", False), ("", False), ("true", True), (" TRUE ", True)])
def test_cleanup_on_unless_explicitly_disabled(value, expected):
    env = {} if value is None else {"ROOM_CLEANUP_ENABLED": value}
    assert cleanup_enabled(env) is expected


class FakeRepo:
    def __init__(self, rows, changed=()):
        self.rows, self.changed, self.deleted, self.cutoffs = rows, set(changed), [], None

    def stale_rooms(self, lobby_cutoff, in_progress_cutoff, finished_cutoff, limit):
        self.cutoffs = (lobby_cutoff, in_progress_cutoff, finished_cutoff, limit)
        return self.rows

    def delete_room_and_chains(self, session_code, etag):
        if session_code in self.changed:
            raise RoomChangedError(session_code)
        self.deleted.append((session_code, etag))


def row(code, status, age):
    return {"roomId": code, "status": status, "_ts": ts(age), "_etag": f"etag-{code}"}


def test_cleanup_deletes_expired_rooms_with_their_etag():
    repo = FakeRepo([row("AAAA", "lobby", timedelta(hours=1)), row("BBBB", "finished", timedelta(days=5))])
    summary = cleanup_once(repo, NOW, LIMITS)
    assert repo.deleted == [("AAAA", "etag-AAAA"), ("BBBB", "etag-BBBB")]
    assert (summary.deleted, summary.skipped) == (2, 0)


def test_cleanup_passes_per_status_cutoffs_to_the_query():
    repo = FakeRepo([])
    cleanup_once(repo, NOW, LIMITS, batch_size=7)
    assert repo.cutoffs == (ts(timedelta(minutes=30)), ts(timedelta(hours=2)), ts(timedelta(hours=72)), 7)


def test_cleanup_skips_a_room_that_is_not_actually_expired():
    repo = FakeRepo([row("CCCC", "composing", timedelta(minutes=10))])
    summary = cleanup_once(repo, NOW, LIMITS)
    assert repo.deleted == []
    assert summary.skipped == 1


def test_cleanup_skips_a_room_that_became_active_after_it_was_read():
    repo = FakeRepo([row("DDDD", "lobby", timedelta(hours=1)), row("EEEE", "lobby", timedelta(hours=1))],
                    changed={"DDDD"})
    summary = cleanup_once(repo, NOW, LIMITS)
    assert repo.deleted == [("EEEE", "etag-EEEE")]
    assert (summary.deleted, summary.skipped) == (1, 1)