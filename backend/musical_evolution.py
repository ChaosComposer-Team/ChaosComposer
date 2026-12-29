"""Deterministic comparison of the musical versions saved in one chain.

Works on the persisted pattern documents only. It does not depend on the editor,
the sound library or any AI service. See docs/musical-evolution.md.

Steps are described as 1-16 in text, because that is how players count them. Longer
patterns also name the bar. The machine-readable events keep the stored zero-based `start`.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json

from pydantic import ValidationError

from models import MELODIC_INSTRUMENTS, STEPS_PER_BAR, parse_musical_pattern

ANALYSIS_VERSION = "evolution-v2"
# Longer lists of notes are summarised by bar in a multi-bar pattern.
MAX_LISTED_EVENTS = 12
PERCUSSION_ORDER = ("kick", "snare", "hihat", "clap", "tom")
MELODIC_ORDER = ("bass", "synth", "piano")
INSTRUMENT_ORDER = PERCUSSION_ORDER + MELODIC_ORDER
INSTRUMENT_NAMES = {
    "kick": "kick", "snare": "snare", "hihat": "hi-hat", "clap": "clap", "tom": "tom",
    "bass": "bass", "synth": "synth", "piano": "piano",
}
# Version 1.0 patterns store melodic steps without pitch. The shared player uses these.
LEGACY_PITCH = {"bass": 36, "synth": 60, "piano": 60}
_PITCH_CLASSES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def pitch_name(pitch: int) -> str:
    return f"{_PITCH_CLASSES[pitch % 12]}{pitch // 12 - 1}"


def plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


@dataclass(frozen=True, order=True)
class Event:
    """One hit or note. `duration` is None when the saved format does not record it."""

    instrument: str
    start: int
    pitch: int | None = None
    duration: int | None = None

    @property
    def key(self) -> tuple[str, int | None, int]:
        # Saved notes have no IDs, and a pattern cannot hold two notes with the same
        # instrument, pitch and start. This is the only match that the data can prove.
        return self.instrument, self.pitch, self.start

    def public(self) -> dict:
        return {"instrument": self.instrument, "pitch": self.pitch, "start": self.start, "duration": self.duration}


@dataclass(frozen=True)
class Snapshot:
    schema_version: str
    tempo: float
    events: tuple[Event, ...]
    recordings: tuple[str, ...] = ()
    steps: int = STEPS_PER_BAR

    @property
    def bars(self) -> int:
        return self.steps // STEPS_PER_BAR

    def by_key(self) -> dict:
        return {event.key: event for event in self.events}

    def instruments(self) -> list[str]:
        used = {event.instrument for event in self.events}
        return [name for name in INSTRUMENT_ORDER if name in used] + sorted(used - set(INSTRUMENT_ORDER))

    def of(self, instrument: str) -> list[Event]:
        return [event for event in self.events if event.instrument == instrument]


def read_snapshot(pattern) -> Snapshot | None:
    """Normalise a saved pattern. None means the data is unavailable, not silent."""
    try:
        parsed = parse_musical_pattern(pattern)
    except (ValidationError, TypeError):
        return None
    events = []
    for track in parsed.tracks:
        instrument = track.instrument.strip().lower()
        if parsed.schema_version == "2.0" and instrument in MELODIC_INSTRUMENTS:
            events += [Event(instrument, note.start, note.pitch, note.duration) for note in track.notes]
        else:
            pitch = LEGACY_PITCH.get(instrument)
            events += [Event(instrument, step, pitch) for step, active in enumerate(track.steps) if active]
    order = {name: index for index, name in enumerate(INSTRUMENT_ORDER)}
    events.sort(key=lambda event: (order.get(event.instrument, 99), event.instrument, event.start, event.pitch or 0))
    return Snapshot(
        parsed.schema_version, float(parsed.tempo), tuple(dict.fromkeys(events)),
        tuple(getattr(parsed, "recordings", ()) or ()), parsed.step_count,
    )


def tempo_text(value: float) -> str:
    return f"{value:g}"


def _join(values) -> str:
    values = [str(value) for value in values]
    return values[0] if len(values) == 1 else f"{', '.join(values[:-1])} and {values[-1]}"


def bars_text(bars) -> str:
    return f"{'bar' if len(bars) == 1 else 'bars'} {_join(bars)}"


def place(start: int, bars: int) -> str:
    """Where a note starts, as the editor numbers it."""
    step = f"step {start % STEPS_PER_BAR + 1}"
    return step if bars == 1 else f"bar {start // STEPS_PER_BAR + 1} {step}"


def step_text(events, bars: int = 1) -> str:
    by_bar: dict[int, list[int]] = {}
    for start in sorted({event.start for event in events}):
        by_bar.setdefault(start // STEPS_PER_BAR + 1, []).append(start % STEPS_PER_BAR + 1)
    texts = [(bar, f"{'step' if len(steps) == 1 else 'steps'} {', '.join(map(str, steps))}") for bar, steps in by_bar.items()]
    return "; ".join(text if bars == 1 else f"bar {bar} {text}" for bar, text in texts)


def event_bars(events) -> list[int]:
    return sorted({event.start // STEPS_PER_BAR + 1 for event in events})


def rhythm_period(events, steps: int = STEPS_PER_BAR) -> int | None:
    """Smallest number of steps after which an instrument's rhythm repeats exactly."""
    starts = {event.start for event in events}
    if not starts:
        return None
    for period in (1, 2, 4, 8, 16, 32):
        if period < steps and steps % period == 0 and all(
            (step in starts) == ((step + period) % steps in starts) for step in range(steps)
        ):
            return period
    return None


def form_text(snapshot: Snapshot) -> str:
    """How much starts in each bar, and which bars are exactly the same."""
    content = [
        frozenset(
            (event.instrument, event.pitch, event.start % STEPS_PER_BAR, event.duration)
            for event in snapshot.events if event.start // STEPS_PER_BAR == bar
        ) for bar in range(snapshot.bars)
    ]
    groups: dict[frozenset, list[int]] = {}
    for number, bar in enumerate(content, 1):
        groups.setdefault(bar, []).append(number)
    text = f"Notes and hits starting in each bar: {', '.join(str(len(bar)) for bar in content)}."
    repeated = [bars for bar, bars in groups.items() if bar and len(bars) > 1]
    if repeated:
        same = [f"bars {_join(bars)} are identical" for bars in repeated]
        text += f" {'; '.join(same).capitalize()}."
    return text


def chord_starts(snapshot: Snapshot) -> dict[str, set[int]]:
    """Steps where one melodic instrument starts two or more pitches together."""
    chords = {}
    for instrument in MELODIC_ORDER:
        counts = Counter(event.start for event in snapshot.of(instrument))
        steps = {step for step, count in counts.items() if count > 1}
        if steps:
            chords[instrument] = steps
    return chords


def _measure(snapshot: Snapshot) -> dict:
    ranges = {}
    for instrument in MELODIC_ORDER:
        pitches = [event.pitch for event in snapshot.of(instrument)]
        # Fixed playback pitches of the old format are not a composed range.
        if pitches and snapshot.schema_version == "2.0":
            ranges[instrument] = {"lowest": pitch_name(min(pitches)), "highest": pitch_name(max(pitches))}
    return {
        "events": len(snapshot.events),
        "active_steps": len({event.start for event in snapshot.events}),
        "instruments": snapshot.instruments(),
        "pitch_ranges": ranges,
        "chords": sum(len(steps) for steps in chord_starts(snapshot).values()),
        "recordings": len(snapshot.recordings),
        "tempo": snapshot.tempo,
    }


def _compare(before: Snapshot, after: Snapshot) -> dict:
    old, new = before.by_key(), after.by_key()
    resized = []
    for key in new:
        # A missing duration (old format) cannot support a length claim.
        if key in old and None not in (old[key].duration, new[key].duration) and old[key].duration != new[key].duration:
            resized.append((old[key], new[key]))
    return {
        "added": [new[key] for key in new if key not in old],
        "removed": [old[key] for key in old if key not in new],
        "resized": resized,
        "kept": sum(key in old for key in new) - len(resized),
        "instruments_added": [name for name in after.instruments() if name not in before.instruments()],
        "instruments_removed": [name for name in before.instruments() if name not in after.instruments()],
        "tempo_change": {"from": before.tempo, "to": after.tempo} if before.tempo != after.tempo else None,
        "recordings_added": len(set(after.recordings) - set(before.recordings)),
        "recordings_removed": len(set(before.recordings) - set(after.recordings)),
    }


def _is_changed(diff: dict) -> bool:
    return any(diff[key] for key in ("added", "removed", "resized", "tempo_change", "recordings_added", "recordings_removed"))


def _impact(diff: dict) -> float:
    """Rough size of a change, used only to choose the biggest turning point."""
    tempo = diff["tempo_change"]
    return (
        len(diff["added"]) + len(diff["removed"]) + len(diff["resized"]) / 2
        + 4 * (len(diff["instruments_added"]) + len(diff["instruments_removed"]))
        + (abs(tempo["to"] - tempo["from"]) / tempo["from"] * 20 if tempo else 0)
    )


def _group(events) -> dict[str, list[Event]]:
    grouped: dict[str, list[Event]] = {}
    for event in events:
        grouped.setdefault(event.instrument, []).append(event)
    return grouped


def _noun(instrument: str, count: int) -> str:
    return plural(count, "note" if instrument in MELODIC_INSTRUMENTS else "hit")


def _describe(instrument: str, events: list[Event], source: Snapshot) -> str:
    # The old format stores no pitch, so describe only the steps that it recorded.
    if instrument in MELODIC_INSTRUMENTS and source.schema_version == "2.0":
        if source.bars > 1 and len(events) > MAX_LISTED_EVENTS:
            return f"in {bars_text(event_bars(events))}"
        return ", ".join(f"{pitch_name(event.pitch)} at {place(event.start, source.bars)}" for event in events)
    return step_text(events, source.bars)


def _period_text(period: int) -> str:
    if period < STEPS_PER_BAR:
        return plural(period, "step")
    return "bar" if period == STEPS_PER_BAR else f"{period // STEPS_PER_BAR} bars"


def _version_evidence(number: int, snapshot: Snapshot, measured: dict, before: Snapshot | None, diff: dict | None) -> list[dict]:
    items = []

    def add(suffix: str, text: str) -> None:
        items.append({"id": f"v{number}.{suffix}", "version": number, "text": text})

    if diff is None:
        if snapshot.events:
            parts = ", ".join(
                f"{INSTRUMENT_NAMES.get(name, name)} {_noun(name, len(snapshot.of(name)))}" for name in snapshot.instruments()
            )
            verb = "Starts" if number == 1 else "Plays"
            add("start", f"{verb} at {tempo_text(snapshot.tempo)} BPM with {parts}.")
    else:
        if diff["tempo_change"]:
            add("tempo", f"Tempo changes from {tempo_text(before.tempo)} to {tempo_text(snapshot.tempo)} BPM.")
        for name in diff["instruments_added"]:
            add(f"enter.{name}", f"{INSTRUMENT_NAMES.get(name, name)} joins with {_noun(name, len(snapshot.of(name)))}.")
        for name in diff["instruments_removed"]:
            add(f"exit.{name}", f"{INSTRUMENT_NAMES.get(name, name)} disappears; it had {_noun(name, len(before.of(name)))}.")
        gained, lost = _group(diff["added"]), _group(diff["removed"])
        for name in sorted({*gained, *lost}, key=list({**gained, **lost}).index):
            title, arrived, gone = INSTRUMENT_NAMES.get(name, name), gained.get(name, []), lost.get(name, [])
            if arrived and gone:
                # One fact. Two separate ones read as if the part had grown.
                old_count, new_count = len(before.of(name)), len(snapshot.of(name))
                total = f"still {_noun(name, new_count)}" if old_count == new_count else f"from {old_count} to {_noun(name, new_count)}"
                add(f"redraw.{name}", f"{title} is redrawn: {_noun(name, len(gone))} out ({_describe(name, gone, before)}), "
                                      f"{len(arrived)} in ({_describe(name, arrived, snapshot)}), {total} in total.")
            elif arrived:
                add(f"added.{name}", f"{title} gains {_noun(name, len(arrived))}: {_describe(name, arrived, snapshot)}.")
            else:
                add(f"removed.{name}", f"{title} loses {_noun(name, len(gone))}: {_describe(name, gone, before)}.")
        resized = _group([new for _, new in diff["resized"]])
        lengths = {new.key: (old.duration, new.duration) for old, new in diff["resized"]}
        for name, events in resized.items():
            text = ", ".join(
                f"{pitch_name(event.pitch)} at {place(event.start, snapshot.bars)} from {lengths[event.key][0]} to {lengths[event.key][1]}"
                for event in events
            ) if snapshot.bars == 1 or len(events) <= MAX_LISTED_EVENTS else f"in {bars_text(event_bars(events))}"
            add(f"length.{name}", f"{INSTRUMENT_NAMES.get(name, name)} changes the length of {_noun(name, len(events))} (in steps): {text}.")
        old_measured = _measure(before)
        if old_measured["active_steps"] != measured["active_steps"]:
            add("density", f"With all parts together, steps with something starting go from {old_measured['active_steps']} to {measured['active_steps']} out of {snapshot.steps}.")
        if old_measured["chords"] != measured["chords"]:
            add("chords", f"Places where one instrument starts several notes together go from {old_measured['chords']} to {measured['chords']}.")
        if diff["recordings_added"] or diff["recordings_removed"]:
            add("recordings", f"Attached recordings go from {len(before.recordings)} to {len(snapshot.recordings)}. Their content is not analysed.")
        touched = event_bars(diff["added"] + diff["removed"] + [new for _, new in diff["resized"]])
        if snapshot.bars > 1 and touched:
            kept = [bar for bar in range(1, snapshot.bars + 1) if bar not in touched]
            rest = f" {bars_text(kept).capitalize()} {'keeps' if len(kept) == 1 else 'keep'} exactly the same notes and hits." if kept else ""
            add("bars", f"The changed notes and hits start in {bars_text(touched)}.{rest}")
        if not _is_changed(diff):
            add("unchanged", "Exactly the same music as the version before.")
    if not snapshot.events:
        add("empty", "There are no notes or hits in this version.")
    elif snapshot.bars > 1 and (before is None or form_text(before) != form_text(snapshot)):
        add("form", form_text(snapshot))
    for name in snapshot.instruments():
        period = rhythm_period(snapshot.of(name), snapshot.steps)
        previous = rhythm_period(before.of(name), before.steps) if before else None
        if period and period != previous:
            add(f"rhythm.{name}", f"{INSTRUMENT_NAMES.get(name, name)} rhythm repeats exactly every {_period_text(period)}.")
    return items


def _chips(diff: dict | None, measured: dict, before: Snapshot | None, status: str) -> list[dict]:
    """Compact facts for the contributor card, most noticeable first."""
    if status == "unavailable":
        return [{"kind": "neutral", "text": "Music unavailable"}]
    chips = []
    if diff is None:
        chips.append({"kind": "neutral", "text": f"{tempo_text(measured['tempo'])} BPM"})
        if measured["events"]:
            chips.append({"kind": "added", "text": plural(len(measured["instruments"]), "instrument")})
    else:
        tempo = diff["tempo_change"]
        if tempo:
            chips.append({"kind": "tempo", "text": f"{tempo_text(tempo['from'])} → {tempo_text(tempo['to'])} BPM"})
        chips += [{"kind": "added", "text": f"{INSTRUMENT_NAMES.get(name, name).capitalize()} joins"} for name in diff["instruments_added"]]
        chips += [{"kind": "removed", "text": f"{INSTRUMENT_NAMES.get(name, name).capitalize()} leaves"} for name in diff["instruments_removed"]]
        if diff["added"]:
            chips.append({"kind": "added", "text": f"+{len(diff['added'])} added"})
        if diff["removed"]:
            chips.append({"kind": "removed", "text": f"−{len(diff['removed'])} removed"})
        if diff["resized"]:
            chips.append({"kind": "changed", "text": f"{len(diff['resized'])} resized"})
        if diff["recordings_added"]:
            chips.append({"kind": "added", "text": f"+{plural(diff['recordings_added'], 'recording')}"})
        if diff["recordings_removed"]:
            chips.append({"kind": "removed", "text": f"−{plural(diff['recordings_removed'], 'recording')}"})
        if status == "unchanged":
            chips.append({"kind": "neutral", "text": "No changes"})
    if not measured["events"]:
        chips.append({"kind": "neutral", "text": "Silence"})
    return chips


def _origins(snapshots: list[Snapshot | None]) -> dict[tuple, int]:
    """The version number since which each final event has been present without a break."""
    origins = {}
    final = snapshots[-1]
    if final is None:
        return origins
    for key in final.by_key():
        origin = len(snapshots) - 1
        while origin and snapshots[origin - 1] is not None and key in snapshots[origin - 1].by_key():
            origin -= 1
        origins[key] = origin + 1
    return origins


def _overall(snapshots: list[Snapshot | None], impacts: list[float]) -> tuple[dict, list[dict]]:
    evidence = []

    def add(suffix: str, text: str) -> None:
        evidence.append({"id": f"overall.{suffix}", "version": None, "text": text})

    first, last = snapshots[0], snapshots[-1]
    turning_point = impacts.index(max(impacts)) + 1 if max(impacts, default=0) > 0 else None
    origins = _origins(snapshots)
    overall = {"turning_point_version": turning_point, "origins": origins, "survivors": None,
               "unchanged_instruments": [], "diff": None}
    if turning_point:
        add("turning_point", f"Version {turning_point} makes the largest measured change.")
    if first is None or last is None:
        return overall, evidence
    diff = _compare(first, last)
    overall["diff"] = diff
    if diff["tempo_change"]:
        add("tempo", f"From first to final version the tempo goes from {tempo_text(first.tempo)} to {tempo_text(last.tempo)} BPM.")
    else:
        add("tempo", f"The first and final versions share the same tempo, {tempo_text(first.tempo)} BPM.")
    add("events", f"Total notes and hits: {len(first.events)} in the first version, {len(last.events)} in the final version.")
    names = lambda values: ", ".join(INSTRUMENT_NAMES.get(name, name) for name in values) or "none"  # noqa: E731
    add("instruments", f"Instruments used first: {names(first.instruments())}. Instruments used at the end: {names(last.instruments())}.")
    if all(snapshots):
        surviving = set(first.by_key())
        for snapshot in snapshots[1:]:
            surviving &= set(snapshot.by_key())
        overall["survivors"] = len(surviving)
        if first.events:
            add("survivors", f"{len(surviving)} of the {plural(len(first.events), 'original event')} appear in every version.")
        for name in first.instruments():
            if all(snapshot.of(name) == first.of(name) for snapshot in snapshots[1:]):
                overall["unchanged_instruments"].append(name)
                add(f"motif.{name}", f"The {INSTRUMENT_NAMES.get(name, name)} part from version 1 is identical in every version.")
    if last.events:
        text = "; ".join(f"version {number}: {count}" for number, count in sorted(Counter(origins.values()).items()))
        add("origins", f"Where the events in the final version first came from — {text}.")
    return overall, evidence


def analyse_versions(versions: list[dict]) -> dict:
    """Compare saved chain versions in round order.

    Returns internal data: snapshots and events are Python objects. Use
    `public_facts` for anything sent to a browser.
    """
    ordered = sorted(versions, key=lambda version: version["round"])
    snapshots = [read_snapshot(version.get("pattern")) for version in ordered]
    aliases: dict[str, str] = {}
    results, impacts = [], []
    for index, (version, snapshot) in enumerate(zip(ordered, snapshots)):
        number = index + 1
        alias = aliases.setdefault(version["player_id"], f"P{len(aliases) + 1}")
        before = snapshots[index - 1] if index else None
        entry = {
            "number": number, "version_id": version["version_id"], "round": version["round"],
            "player_id": version["player_id"], "alias": alias, "snapshot": snapshot, "previous": before,
            "diff": None, "measured": None, "evidence": [],
        }
        if snapshot is None:
            entry["status"] = "unavailable"
            entry["evidence"] = [{"id": f"v{number}.unavailable", "version": number, "text": "This version's music could not be read."}]
            impacts.append(0)
        else:
            entry["measured"] = _measure(snapshot)
            if before is not None:
                entry["diff"] = _compare(before, snapshot)
            if index == 0:
                entry["status"] = "first"
            elif before is None:
                entry["status"] = "incomparable"
            else:
                entry["status"] = "changed" if _is_changed(entry["diff"]) else "unchanged"
            entry["evidence"] = _version_evidence(number, snapshot, entry["measured"], before, entry["diff"])
            impacts.append(_impact(entry["diff"]) if entry["diff"] else 0)
        entry["chips"] = _chips(entry["diff"], entry["measured"], before, entry["status"])
        results.append(entry)
    overall, evidence = _overall(snapshots, impacts) if results else ({}, [])
    return {"versions": results, "overall": overall, "evidence": evidence, "aliases": aliases}


def public_facts(entry: dict) -> dict:
    """Facts and exact changes for one version. Contains nothing about later versions."""
    diff = entry["diff"]
    return {
        "status": entry["status"],
        "chips": entry["chips"],
        "facts": [item["text"] for item in entry["evidence"]],
        "changes": None if diff is None else {
            "added": [event.public() for event in diff["added"]],
            "removed": [event.public() for event in diff["removed"]],
            "resized": [{**new.public(), "previous_duration": old.duration} for old, new in diff["resized"]],
        },
    }


def chain_revision(chain: dict) -> str:
    """Identify the exact saved history that an analysis belongs to."""
    versions = sorted(chain.get("versions") or [], key=lambda version: version["round"])
    content = [chain.get("original_prompt"), [
        [version["version_id"], version["round"], version["player_id"], version["pattern"]] for version in versions
    ]]
    digest = hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return digest[:16]
