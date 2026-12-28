"""Server-owned timeline for the shared musical reveal inside `prompt_reveal`.

The whole schedule is fixed when the phase starts, so the current stage follows from
the server clock. No client message or per-stage write is needed to move on. Only the
host's "next" command changes the schedule.
"""
from datetime import datetime, timedelta

INTRO_SECONDS = 4.0
# Time for a handover animation, fetching the new version and preparing its sounds.
HANDOVER_SECONDS = 2.2
FINALE_SECONDS = 16.0
FINAL_VERSION_SECONDS = 8.0


def _version_seconds(count: int) -> float:
    """Shorter turns for longer chains keep the whole reveal bounded."""
    return 6.0 if count <= 4 else 5.0 if count <= 6 else 4.0


def _play_seconds(tempo: float, target: float) -> float:
    """Whole bars nearest to the target. A pattern is always one 4/4 bar."""
    bar = 240 / tempo
    return max(1, round(target / bar)) * bar


def build_reveal(tempos: list[float], now: datetime) -> dict:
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
        last = number == len(tempos)
        add("version", number, HANDOVER_SECONDS,
            _play_seconds(tempo, FINAL_VERSION_SECONDS if last else _version_seconds(len(tempos))))
    add("finale", len(tempos), HANDOVER_SECONDS, _play_seconds(tempos[-1], FINALE_SECONDS))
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
