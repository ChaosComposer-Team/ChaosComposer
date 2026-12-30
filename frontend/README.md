# ChaosComposer beat sequencer

ChaosComposer's React application includes the multiplayer lobby, prompt
submission and music editor, as well as the standalone Beat lab.

## Phase 2 game flow

Create or join a room, ready up, and let the host start the game. The prompt
screen validates trimmed prompts of 1–500 characters, shows the server deadline
and submission progress, and opens the existing music editor when composing
starts. Requests send the player token in the `X-Player-Token` header.
Credentials and unresolved prompt retries are stored for the current tab;
the backend remains authoritative.

The lobby can mount the editor directly with its authenticated session:

```tsx
import MusicEditor from './game/MusicEditor'

<MusicEditor session={playerSession} />
```

`playerSession` contains `session_code`, `player_id` and `player_token`, using
the names from `backend/models.py`. Remount the page when changing players or
rooms. The default API prefix is `/api`. During `npm run dev`, Vite proxies that
prefix to `http://127.0.0.1:7071`. For a hosted backend, set
`VITE_API_BASE_URL=https://<function-app-host>/api` in `frontend/.env.local`
and restart Vite. The backend must allow the frontend origin and
`X-Player-Token`/`Content-Type` headers through CORS. Keep secrets out of Vite
environment variables, which are public browser configuration.

The editor calls the existing gameplay contracts:

| Request | Editor behaviour |
| --- | --- |
| `GET /api/sessions/{session_code}` | Refresh phase, current round and submission progress via SignalR events, with 15–20 s jittered reconciliation while connected and 2 s polling fallback when disconnected |
| `GET /api/sessions/{session_code}/assignment` | Show the assigned prompt in round 1; load only the incoming pattern in rounds 2+ |
| `POST /api/sessions/{session_code}/submissions` | Send `chain_id`, `expected_round`, `submission_id` and the pattern JSON |

The backend owns automatic round advancement after all submissions persist.
The editor waits for that state change, loads the next assignment and resets
the grid. Repeated room updates preserve edits within the same assignment.
An incoming pattern with fewer tracks can gain instruments through **Add
instrument**. Drums and piano use bundled samples with Web Audio synthesis
fallback; bass and synth use local Web Audio synthesis.

Before posting, the editor saves the exact submission in sessionStorage with a
unique ID. An uncertain result locks that version and offers **Retry submission**.
Retries, including after reloading and reconnecting with the same credentials
in the same tab, reuse the saved ID and payload. Validation rejection unlocks
editing. Tokens are excluded from the saved submission and pattern export.

The backend implements start, prompt submission, assignments and pattern
submission. All genuine submissions advance immediately; expired phases are
reconciled by the server's timer using labelled fallbacks. The editor polls
room state to detect round changes.

The reveal, version explorer and shared countdown are described in
[Musical evolution reveal](../docs/musical-evolution.md).

Hosted frontend deployment uses the existing public `VITE_API_BASE_URL`
configuration and deploys automatically to **GitHub Pages** via
`.github/workflows/pages-deploy.yml` (see [Azure setup runbook](../docs/azure-setup.md)
for backend CORS and optional Azure Storage static website notes).

### Verify the editor independently

From `frontend`, run `npm test` without Azure credentials or a running game.
The React integration tests use mocked HTTP responses to verify prompt privacy,
incoming pattern editing, added instruments, round changes, progress, duplicate
protection, validation errors and network retry/reload behaviour. Audio tests
and pattern round-trip tests run in the same suite. For real browser audio,
run the standalone sequencer checks below.

For the team integration check, open the hosted frontend in at least two
browsers with different players. Complete the prompt phase, then check each
editor's round-one prompt. Submit all players' patterns and verify that round
2 loads the saved incoming notes and tempo while hiding the original prompt.
Repeat through the final round and confirm the completed-game message. Test
an interrupted submission and retry with the same ID. This checks deployment,
Cosmos persistence and the browser handoff together once a room can reach
the composing phase.

## Run and check

Use Node.js 22.22.2 or a compatible newer release, then run these commands from `frontend`.

On Windows, if `npm config get os` reports `linux`, restore native Windows
optional dependencies by running `npm ci --os=win32 --cpu=x64` on an x64 PC.
If the global Node installation is older, use
`npm exec --yes --package=node@22.22.2 -c 'npm test && npm run lint && npm run build'`
to execute the checks with an isolated compatible runtime.

```sh
npm ci
npm run dev
```

Open the local URL printed by Vite. Toggle steps with a mouse, or focus a step
with Tab and use Space or Enter. Play loops the pattern: one 4/4 bar here, and 1 to 4
bars in a game, as the host chose.
Stop cancels queued notes and the next Play starts from step 1. Tempo accepts
30–300 BPM, including fractional values. Edits affect upcoming audio within
the 100 ms scheduling window. Playback stops when the tab is hidden.

Save in browser stores one pattern using localStorage. Load saved restores it,
including after a page reload. Export JSON downloads `chaoscomposer-pattern.json`.
Import JSON validates a local file before replacing the current pattern. Clear
steps stops playback and clears the active grid. A saved pattern can be loaded
again after clearing.

```sh
npm test
npm run build
npm run lint
```

## Pattern contract

The implementation follows `backend/models.py`, the instrument allow-list in
`backend/pattern_store.py`, and `backend/schemas/sample_pattern_v2.json`.

- `schema_version` is `"2.0"` (legacy `"1.0"` patterns are migrated on load) and
  `step_count` is `16`, `32`, `48` or `64` (1–4 bars of 16 steps).
- `tempo` is a number from 30 to 300.
- `tracks` contains unique instrument IDs, `step_count` boolean `steps` per track,
  and pitched `notes` (MIDI 0–127, up to 512 per track) for melodic instruments.
- Supported IDs are `kick`, `snare`, `hihat`, `clap`, `tom`, `bass`, `synth`,
  and `piano`. Imports normalize case and surrounding whitespace as the backend
  validator does. Export writes the canonical lower-case IDs.
- Imported track order and subsets are preserved. Unknown fields and invalid
  data produce a visible error and leave the current pattern available.

Drums and piano play bundled audio samples (with local Web Audio synthesis
fallback), while bass and synth use local Web Audio synthesis. `BeatSequencer`
owns the editing state, `pattern.ts` handles interchange, and `SequencerPlayer`
schedules audio. Playback creates/resumes AudioContext from the Play gesture
and releases audio resources on unmount.

## Browser acceptance check

1. Activate Kick steps 1, 5, 9 and 13, and Snare steps 5 and 13. Toggle a note
   off and back on. Press Play and check the moving step marker and audible beat.
2. Change tempo while playing, then Stop and Play. Confirm the loop starts at 1.
3. Save in browser, clear the grid, and Load saved. Reload the page and load
   again. Check the notes and tempo.
4. Export JSON and reimport it. Import the backend sample file and confirm its
   three tracks, then try malformed JSON and check that the grid is preserved.
5. At a narrow viewport, scroll to step 16. Instrument names should stay
   visible while you edit the last column. Switch
   tabs during playback and confirm that playback stops.

Vitest covers immutable note editing, backend fixture round-trips, malformed
imports, scheduling, live edits, tempo changes, cancellation during startup,
and audio cleanup. Browser playback requires an audio-capable browser and an
output device.
