"""Server-owned timeline for the shared musical reveal inside `prompt_reveal`.

The whole schedule is fixed when the phase starts, so the current stage follows from
the server clock. No client message or per-stage write is needed to move on. Only the
host's "next" command changes the schedule.
"""
from datetime import datetime, timedelta
from math import ceil

INTRO_SECONDS = 4.0
# Time for a handover animation, fetching the new version and preparing its sounds.
HANDOVER_SECONDS = 2.2
FINALE_SECONDS = 16.0
# Every version loops for at least this long, so that its commentary can be read.
VERSION_SECONDS = 8.0


def _play_seconds(tempo: float, target: float, bars: int) -> float:
    """The fewest complete plays of the pattern that last at least the target.

    A slow four-bar version takes longer than the target, because it always plays to its end.
    """
    loop = 240 / tempo * bars
    return ceil(target / loop - 1e-6) * loop


def build_reveal(tempos: list[float], now: datetime, bars: int = 1) -> dict:
    stages = []
    at = now

    def add(kind: str, version: int | None, lead: float, play: float) -> None:
        nonlocal at
        plays_at = at + timedelta(seconds=lead)
        end = plays_at + timedelta(seconds=play)
        stages.append({
            "kind": kind, "version": version, "start_at": at.isoformat(),
            "play_at": plays_at.isoformat() if version else None, "end_at": end.isoformat(),
        })
        at = end

    add("intro", None, 0, INTRO_SECONDS)
    for number, tempo in enumerate(tempos, 1):
        add("version", number, HANDOVER_SECONDS, _play_seconds(tempo, VERSION_SECONDS, bars))
    add("finale", len(tempos), HANDOVER_SECONDS, _play_seconds(tempos[-1], FINALE_SECONDS, bars))
    return {"schema_version": 1, "revision": 1, "stages": stages}


def reveal_deadline(reveal: dict) -> datetime:
    return datetime.fromisoformat(reveal["stages"][-1]["end_at"])


def current_stage(reveal: dict, now: datetime) -> int:
    """Index of the last stage that has started."""
    index = 0
    for position, stage in enumerate(reveal["stages"]):
        if datetime.fromisoformat(stage["start_at"]) <= now:
            index = position
    return index


def skip_stage(reveal: dict, now: datetime) -> dict | None:
    """End the current stage now and keep the length of all later stages.

    Returns None when the current stage is the last one.
    """
    index = current_stage(reveal, now)
    if index == len(reveal["stages"]) - 1:
        return None
    shift = now - datetime.fromisoformat(reveal["stages"][index]["end_at"])
    stages = [dict(stage) for stage in reveal["stages"]]
    stages[index]["end_at"] = now.isoformat()
    for stage in stages[index + 1:]:
        for key in ("start_at", "play_at", "end_at"):
            if stage[key]:
                stage[key] = (datetime.fromisoformat(stage[key]) + shift).isoformat()
    return {**reveal, "revision": reveal["revision"] + 1, "stages": stages}


def shift_reveal(reveal: dict, paused_at: datetime, length: timedelta) -> dict:
    """Continue after a pause at the same place in the current stage.

    The current stage keeps its start time, which decides the commentary that the room
    has already seen.
    """
    index = current_stage(reveal, paused_at)
    stages = [dict(stage) for stage in reveal["stages"]]
    for position, stage in enumerate(stages[index:]):
        for key in ("play_at", "end_at") if position == 0 else ("start_at", "play_at", "end_at"):
            if stage[key]:
                stage[key] = (datetime.fromisoformat(stage[key]) + length).isoformat()
    return {**reveal, "revision": reveal["revision"] + 1, "stages": stages}
