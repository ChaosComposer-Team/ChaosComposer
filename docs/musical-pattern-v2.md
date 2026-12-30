# Musical pattern 2.0 — shared contract
The existing 1.0 payload remains accepted unchanged. Version 2.0 uses the same
tempo (30–300 BPM), 16 sixteenth-note steps per bar, and unique instrument IDs.
A pattern has 1 to 4 bars, given by `step_count`: 16, 32, 48 or 64. Without it, the
length is one bar. Each track has exactly `step_count` boolean steps plus a required notes array. For percussion
(kick, snare, hihat, clap, tom), steps are the hits and notes is empty. For
bass, synth and piano, notes are authoritative; steps are the projection of
note onsets, not sustained notes. Each note has integer MIDI pitch (0–127),
start (from 0) and duration (from 1). A note may cross bar lines but must end
within the pattern. Multiple pitches
can start together; duplicate pitch/start pairs are invalid. Max 512 notes
per track; all eight instruments are supported.

See backend/schemas/sample_pattern_v2.json and sample_pattern_v2_history.json
for fixtures. Chain history and API envelopes are unchanged. Do not infer
pitch changes from legacy 1.0 step arrays: legacy melodic hits use fixed
instrument pitches. Analysis should compare notes by instrument, pitch and
start and detect duration changes separately. A track with no active notes
or hits is silent. Playback uses a shared sixteenth-note clock.

## Composition length
The host chooses 1, 2, 3 or 4 bars in the lobby. `POST /sessions/{code}/start` takes
an optional integer `bars` (1–4, default 1). The room state returns `bars`, and it
cannot change until the next game. Every submission must have `16 * bars` steps, or
the API answers 422 `invalid_pattern`. The AI starter and the silent pattern for a
missed first round have the same length. Rooms and patterns saved before this
setting have no `bars` and count as one bar, so no data migration is needed.

In the editor, one bar fills the grid and the rest scrolls sideways. The bar overview
in the sticky transport shows every note of every instrument, moves both grids
together and can follow playback. Loading a shorter saved pattern leaves the
later bars empty. A longer one is refused, because cutting it would lose music.

Round timers are the same for every length.

## Voice recordings (retired)
The voice recording upload/download endpoints and playback loader have been retired
in favour of structured musical patterns. The optional `recordings` field remains
accepted during deserialization only for backward compatibility with historical
stored patterns; new submissions containing `recordings` are rejected with HTTP `422`.
