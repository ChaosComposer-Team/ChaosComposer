"""Expired room cleanup"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Mapping, Protocol

logger = logging.getLogger(__name__)

BATCH_SIZE = 50


class RoomChangedError(Exception):
    """Raised when room has been modified or deleted since retrieved."""


@dataclass(frozen=True)
class CleanupLimits:
    lobby_idle: timedelta = timedelta(minutes=30)
    in_progress_idle: timedelta = timedelta(hours=2)
    finished_retention: timedelta = timedelta(hours=72)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "CleanupLimits":
        env = os.environ if env is None else env
        defaults = cls()

        def read(name: str, unit: str, default: timedelta) -> timedelta:
            raw = env.get(name)
            try:
                value = float(raw) if raw not in (None, "") else None
            except ValueError:
                value = None
            if value is None or value <= 0:
                return default
            return timedelta(**{unit: value})

        return cls(
            lobby_idle=read("ROOM_LOBBY_IDLE_MINUTES", "minutes", defaults.lobby_idle),
            in_progress_idle=read("ROOM_IN_PROGRESS_IDLE_MINUTES", "minutes", defaults.in_progress_idle),
            finished_retention=read("ROOM_FINISHED_RETENTION_HOURS", "hours", defaults.finished_retention),
        )


def cleanup_enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get("ROOM_CLEANUP_ENABLED", "true").strip().lower() == "true"


def idle_limit(status: str, limits: CleanupLimits) -> timedelta:
    if status == "lobby":
        return limits.lobby_idle
    if status == "finished":
        return limits.finished_retention
    return limits.in_progress_idle


def is_room_expired(room_doc: dict, now: datetime | None = None, limits: CleanupLimits | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    limits = limits or CleanupLimits()
    last_write = room_doc.get("_ts")
    if last_write is None:
        return False
    status = str(room_doc.get("state", {}).get("status", ""))
    age = now - datetime.fromtimestamp(float(last_write), tz=timezone.utc)
    return age > idle_limit(status, limits)


class CleanupRepository(Protocol):
    def stale_rooms(self, lobby_cutoff: int, in_progress_cutoff: int, finished_cutoff: int,
                    limit: int) -> list[dict]: ...

    def delete_room_and_chains(self, session_code: str, etag: str) -> None: ...


@dataclass(frozen=True)
class CleanupSummary:
    deleted: int = 0
    skipped: int = 0


def cleanup_once(repo: CleanupRepository, now: datetime | None = None,
                 limits: CleanupLimits | None = None, batch_size: int = BATCH_SIZE) -> CleanupSummary:
    """Delete up to batch_size expired rooms. Each room is deleted only if untouched since it was read."""
    now = now or datetime.now(timezone.utc)
    limits = limits or CleanupLimits()

    def cutoff(limit: timedelta) -> int:
        return int((now - limit).timestamp())

    rows = repo.stale_rooms(cutoff(limits.lobby_idle), cutoff(limits.in_progress_idle),
                            cutoff(limits.finished_retention), batch_size)
    deleted = skipped = 0
    for row in rows:
        doc = {"_ts": row.get("_ts"), "state": {"status": row.get("status", "")}}
        if not is_room_expired(doc, now, limits):
            skipped += 1
            continue
        try:
            repo.delete_room_and_chains(row["roomId"], row["_etag"])
            deleted += 1
        except RoomChangedError:
            skipped += 1
    return CleanupSummary(deleted=deleted, skipped=skipped)