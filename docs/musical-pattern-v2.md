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

## Optional recordings (AD4)
A v2 pattern may also contain a unique `recordings` array of up to four
32-character lowercase hex IDs. A recording is separate musical material,
not a pitch event. The client records at most ten seconds and caps uploads
at 2 MiB. Server checks container signature and byte size, not codec duration.
Configure a private Azure Blob container with RECORDINGS_BLOB_ENDPOINT
(https://ACCOUNT.blob.core.windows.net) and RECORDINGS_BLOB_CONTAINER.
Grant the Function App managed identity Storage Blob Data Contributor scoped
to that container. Local development uses Azure CLI identity. Apply a blob
lifecycle expiration policy appropriate for coursework data, including
unsubmitted uploads; do not enable public access. Existing rooms and games
without recordings need no new configuration. IDs remain scoped to the
assigned chain and authenticated room members. No recording recognition
or transcription is performed.
