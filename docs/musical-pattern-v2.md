# Musical pattern 2.0 — shared contract
The existing 1.0 payload remains accepted unchanged. Version 2.0 uses the same
tempo (30–300 BPM), 16 sixteenth-note steps per bar, and unique instrument IDs.
Each track has 16 boolean steps plus a required notes array. For percussion
(kick, snare, hihat, clap, tom), steps are the hits and notes is empty. For
bass, synth and piano, notes are authoritative; steps are the projection of
note onsets, not sustained notes. Each note has integer MIDI pitch (0–127),
start (0–15), and duration (1–16, ending within the bar). Multiple pitches
can start together; duplicate pitch/start pairs are invalid. Max 128 notes
per track; all eight instruments are supported.

See backend/schemas/sample_pattern_v2.json and sample_pattern_v2_history.json
for fixtures. Chain history and API envelopes are unchanged. Do not infer
pitch changes from legacy 1.0 step arrays: legacy melodic hits use fixed
instrument pitches. Analysis should compare notes by instrument, pitch and
start and detect duration changes separately. A track with no active notes
or hits is silent. Playback uses a shared sixteenth-note clock.
