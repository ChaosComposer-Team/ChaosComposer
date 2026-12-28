# Musical reveal and awards handover

## Musical evolution reveal

`prompt_reveal` is now a shared, timed reveal of every version, and its length
follows the schedule instead of a fixed 20 seconds. The host actions `reveal_next`
and `reveal_skip`, the `reveal` schedule and the per-version `evolution` data are
described in [Musical evolution reveal](musical-evolution.md). It replaces older
descriptions of this stage below.

## Awards show and final results

When the last vote closes, the whole room sees a full-screen awards show before the
results page. It has four slides: numbers from the game, Fan Favourite, Master Guesser
and the Best Track podium.

- The server stores the current slide in the room as `endgame.show` (`slide`, `auto`,
  `started_at`), so every browser shows the same one.
- The host can press **Back** and **Next**, or **Autoplay**, which changes slide every
  nine seconds. **Skip to results** closes the show for everyone, and **Replay awards**
  on the results page starts it again.
- Other players can skip to the results on their own screen.
- The action is `POST /api/sessions/{code}/endgame/awards` with the usual command
  fields, `slide` (0 to 4, where 4 closes the show) and `auto`. Only the host may use it.
- A game that ends early has no show.

A player who already knew a prompt sees it on the guessing screen, and
`known_prompt_role` says whether they wrote it (`author`) or composed the first version
from it (`composer`).

The host can pause every timed stage. See
[Pausing the timer](musical-evolution.md#pausing-the-timer).

## Commit 4 reliability and playback addendum

Shared listening now receives a durable start time one second after stage entry,
inside the unchanged 45-second deadline. Authenticated endgame responses include
the existing match identity and request/response server timestamps for clock
estimation. The existing sequencer joins the current common grid after recording
loads, stops at the listening deadline/stage exit, and keeps personal controls
local. Healthy SignalR uses reduced safety polling with two-second fallback and
deadline reconciliation. See [realtime playback](realtime-playback.md) for the
audit, exact contracts, compatibility limits, tests and actual live evidence.
Historical references below to optional host starts and browser-wall-clock-only
synchronisation are superseded by this addendum. No Commit 4 deployment occurred.

## Commit 2 AI consumers — queue integration blocked

The independent AI integration work now supplies an authoritative closed-chain
scoring adapter, reveal-gated result projection, Master Guesser averages/ranks
and frontend result/status cards. **Earl's queue producer, worker and canonical
job persistence are not available on accessible team branches**, so no production
AI jobs are submitted or completed. Gameplay continues with `not_requested`
after reveal; do not interpret this as a live asynchronous integration.

See [AI endgame integration and dependency handover](ai-endgame-integration.md)
for exact feature contracts, Master Guesser eligibility/ties, privacy rules,
queue dependencies, test evidence and manual verification steps. The remaining
sections describe the original human endgame implementation; references below
to AI placeholders/null slots are historical and superseded by this addendum.

`ai_evaluation` stays null before prompt reveal. After reveal it exposes the
current chain's safe status/results view. At `finished`,
`results.ai_evaluation` contains the backend Master Guesser summary, overlaid from
current validated records without changing persisted Best Track/Fan Favourite
awards. Pending, failed and missing evaluations never become zero scores. The
existing authenticated reads, SignalR refresh and polling remain the sole client
synchronisation path; worker completion notification is still a missing hook.

## Implemented flow

The last composing round now enters the existing lifecycle's `listening` phase.
Each chain is presented in frozen `chain_ids` order:

`listening → guessing → guess_reveal → prompt_reveal → voting → next chain / finished`

The room document is the authority for stage, active index, deadlines, submissions
and final results. Clients never select the shared chain. The existing Azure
Functions deadline timer and authenticated GET recovery both progress the ending.
Each effective change emits the existing room-scoped `stateChanged` event.
The frontend reuses SignalR reconnection/subscription and polls every two seconds
as a fallback and deadline safety check. Older state versions are ignored.

| Stage | Completion rule |
| --- | --- |
| Listening | Validated host action or 45-second server deadline |
| Guessing | All eligible guesses or 90-second deadline |
| Guess reveal | Eight seconds to read the guesses before revealing the prompt |
| Prompt reveal | End of the [reveal schedule](musical-evolution.md#how-the-shared-reveal-works), or the host skips |
| Voting | Every required favourite and rating received, or 90-second deadline |

Deadlines start when the server enters the stage. A timer outage does not skip the
viewing time of later stages: recovery gives the next stage its own full window.
The timer runs every 15 seconds; active browsers reconcile more frequently.

Prompt owners and round-one assignees are excluded from guessing using persisted
`prompt_chain_ids` and `initial_assignments`. All frozen players can rate, and can
vote for any other legitimate submitted guess. A voter with no alternative guess
has no required favourite vote. Missing players expire without fabricated guesses,
votes or ratings. No new AI service, dependency, key or worker is required.

## Files

New backend files:

- `backend/game/ending.py`: stage rules, knowledge eligibility, deadlines and exact rankings.
- `backend/endgame_service.py`: request validation, private projections, atomic submissions and retry handling.
- `backend/tests/test_endgame.py`: full multiplayer ending, privacy, validation, races, timeouts and scores.
- `backend/tests/ending_helpers.py`: real deadline reconciliation for existing integration tests.

Modified backend files:

- `backend/game/state.py`, `backend/game/lifecycle.py`: extend the existing lifecycle into the ending.
- `backend/models.py`: add the five stage values to the public status contract.
- `backend/gameplay_service.py`: persist the ending and integrate existing conditional saves and deadline recovery.
- `backend/function_app.py`: register and document the end-game API and recover its deadlines on room reads.
- `backend/tests/test_state.py`, `test_realtime.py`, `test_gameplay_integration.py`, `test_deadline_recovery.py`: preserve existing assertions and exercise the new transition before final reveal.
- `backend/tests/test_function_app.py`: verify new route registration, OpenAPI and room-code validation.

New frontend files:

- `frontend/src/game/Endgame.tsx`: listening, guessing, speech-card reveals, attributed history, separate voting and awards.
- `frontend/src/game/CompositionPlayer.tsx`: read-only saved-pattern playback, pause/resume, replay, audio unlocking and shared starts.
- `frontend/src/game/endgameTypes.ts`: end-game API contracts and AI extension boundary.
- `frontend/src/game/endgame.css`: responsive arcade ceremony, podium, player cards and reduced motion.
- `frontend/src/game/Endgame.test.tsx`: component/API, playback, retries, refresh, reconnection, stage updates and awards tests.

Modified frontend files:

- `frontend/src/game/api.ts`: authenticated end-game reads and actions; lifecycle status union.
- `frontend/src/game/MusicEditor.tsx`, `frontend/src/lobby/LobbyRoom.tsx`, `frontend/src/App.tsx`: automatic entry and refreshed-session recovery; full-width ceremony and return to rooms.
- `frontend/src/game/MusicEditor.test.tsx`: assert automatic entry into the shared ending.
- `frontend/src/game/PromptSubmission.test.tsx`: await the existing asynchronous accepted-prompt cleanup before asserting browser storage, avoiding a timing-dependent assertion under load.
- `frontend/src/sequencer/audio.ts`: optional starting step for pause/resume and shared-start offset; existing callers remain compatible.
- `frontend/src/sequencer/audio.test.ts`: verify playback resumes at the requested step.

No unrelated editor, lobby, infrastructure or AI implementation was replaced.

## API

All endpoints require the existing room-scoped `X-Player-Token`. The frozen roster
is checked on every end-game read and action. Responses use `Cache-Control: no-store`.

`GET /api/sessions/{code}/endgame`

Returns `EndgameState` (see `frontend/src/game/endgameTypes.ts`):

- `room`: existing safe `SessionState`, including authoritative status, revision and deadline.
- `stage`, zero-based `chain_index`, `chain_count`.
- `chain`: active chain ID and final saved `pattern` only during listening/guessing.
- `can_guess`, own accepted `my_guess`, `my_favourite`, `my_rating` and submission counts.
- `playback_started_at`: optional host-start timestamp for local audio synchronization.
- `guesses`: `{player_id, text}` only from guess reveal onwards.
- `reveal`: stage times and contributors, only during prompt reveal.
- Attributed `versions`: each one from the start of its own reveal stage onwards.
- `chain.original_prompt`, `prompt_creator_id`, automatic-prompt label and `chain.evolution`: from the reveal finale onwards.
- `favourite_targets`: eligible guess author IDs only during voting.
- `results` and all fully revealed `chains`: only after all tracks complete.
- `ai_evaluation: null`: deliberate future integration slot.

`POST /api/sessions/{code}/endgame/{action}`

Every request includes `chain_id` and `expected_stage`; only the action's value
field is permitted. The player identity always comes from authentication.

| Action | Value | Rule |
| --- | --- | --- |
| `guess` | `text` | Trimmed 1–500 characters; eligible guesser; guessing only |
| `favourite` | `target_player_id` | Another submitted guess author in this chain; voting only |
| `rating` | `rating` | Strict integer 1–5 (booleans, strings and fractional values rejected); voting only |
| `play` | None | Host only; one persisted shared playback start during listening |
| `advance` | None | Host only; complete the matching listening stage |
| `reveal_next` | `reveal_index` | Host only; end the reveal stage with this index |
| `reveal_skip` | None | Host only; go from the reveal to voting |

Accepted submissions are immutable. Exact retries return the current safe state,
including after stage/track advancement; changed duplicates return 409. A stale
host command returns current state without advancing twice. Late new submissions
are rejected. Invalid input/targets return 422, invalid credentials 401,
ineligible players 403, missing rooms 404, conflicts 409 and storage outages 503.

The existing `/reveal` endpoint stays locked until `finished`; it cannot bypass
the per-chain prompt gates. Assignments remain composing-only. No unrestricted
future-chain endpoint was added.

## Cosmos DB schema and concurrency

The existing `id: room`, `type: room`, partition key `/roomId` document gains a
private top-level `endgame` block. Chain and pattern schemas are unchanged.

```json
{
  "schema_version": 1,
  "chain_order": ["<frozen chain ID>"],
  "chain_index": 0,
  "tracks": {
    "<chain ID>": {
      "guesses": {"<player ID>": "<accepted guess>"},
      "favourites": {"<voter ID>": "<guess author ID>"},
      "ratings": {"<player ID>": 5},
      "playback_started_at": "<optional ISO timestamp>",
      "completed_at": "<ISO timestamp after voting>",
      "expired": false
    }
  },
  "ai_evaluation": null,
  "completed_at": "<ISO timestamp when finished>",
  "results": {"best_tracks": [], "fan_favourites": [], "ai_evaluation": null}
}
```

`state.status`, `state.state_version`, `state.round_deadline` and the existing
`round_started_at` hold the stage and timing. `round_index` continues to identify
the final composing round; it is not reused as a reveal index.

Each submission and any resulting transition are written together using the
existing Cosmos `IfNotModified` ETag replacement. Conflicts reread and revalidate
the room (up to eight attempts). The same document therefore atomically protects
all small-room submissions, next-chain selection, completion and persisted scores.
The public session model and end-game projection never serialize this private block.
No container, partition, index, credential or infrastructure change is needed.

Best Track compares exact rational averages before storing/displaying the actual
unrounded numeric average. Display rounds to two decimals. Equal averages share
competition ranks (`1, 1, 3`); chain order breaks only display order within a tie.
Unrated tracks have `average: null`, `rank: null`, and are listed last as Unrated.
Fan Favourite totals only human favourite votes and uses the same joint ranking
rule. A zero-vote room has no announced Fan Favourite winner.

## Manual verification

1. Use a current Node runtime (Node 24 was used for browser-based unit tests).
2. Start Azurite and the Python Azure Functions host in `backend/`, using the
   existing `local.settings.json` and Cosmos access documented in `azure-setup.md`.
   The timer needs Azurite even though game persistence is in Cosmos DB.
3. Run `npm run dev` in `frontend/`; its existing `/api` proxy targets port 7071.
4. Open four independent browser tabs/windows; create and join the same room
   using distinct names. Credentials are stored per tab by the existing session code.
5. Ready everyone, start, submit four original prompts, then submit music through
   all four rounds. Check that the final submission enters Track 01 automatically.
6. Enable audio on each client. Try local play/pause/replay, then host Play together.
   The host can begin guessing; otherwise the server deadline advances everyone.
7. The owner and first assignee should have no guess input. Submit from the other
   two clients. Before completion, verify that another client cannot see the guess.
   Refresh the submitter and verify the private saved guess/waiting state returns.
8. Verify attributed guesses appear together, followed eight seconds later by the
   original prompt. Try each history version and its attribution. Only local audio changes.
9. When voting opens, select another player's guess and submit it. Separately
   select stars and submit the rating. Refresh and check both saved states. Totals
   by guess and average scores must remain hidden.
10. Close one client temporarily; verify that a deadline still advances the room.
    Reopen/reconnect and retrieve the current stage rather than the old local stage.
11. Process every remaining track. No client should choose a future track or read
    its prompt early. When no alternative guess exists, its favourite vote is unavailable.
12. Verify final Best Track averages/counts/contributors, joint ranks, replay, Fan
    Favourite totals/popular guesses and the Master Guesser placeholder. Back to
    rooms ends the browser session; the existing lifecycle has no reset-in-place API.
13. Check narrow/mobile layouts and keyboard operation. Animations follow
    `prefers-reduced-motion`; rating buttons expose labels and selection state.

## Automated checks and live verification

Final checks on 23 December 2026:

| Check | Result |
| --- | --- |
| `backend/.venv/Scripts/python.exe -m pytest tests -q` from `backend/` | 264 passed |
| `npm test` from `frontend/`, with Node 24 on this process's PATH | 77 passed across eight files |
| `npm run build` | Passed (TypeScript and Vite production bundle) |
| `npm run lint` | Passed |
| `git diff --check` | Passed |

A complete real match, room `JQN4`, finished using the local Azure Functions
code and the configured **Azure Cosmos DB** database/container. Luna and Nova
created/joined in independent desktop browser tabs and submitted prompts/music;
Orbit and Pixel initially joined as authenticated API participants. Orbit and
Pixel were subsequently restored in separate isolated browser clients, where
playback, historical versions, private guesses, vote submission, rating submission,
refresh recovery, cross-client state, mobile width and final results were checked.
The clients used real saved musical chains and the production API handlers.

The run deliberately left browser participants inactive for later stages. Server
deadlines completed all four chains, including a one-guess track and a no-guess
track, without AI. Each track received two real ratings (4 and 5), giving four
joint first places at **4.50**, with missing ratings excluded. Fan Favourite totals
were **Orbit 2, Pixel 2, Nova 1, Luna 0**, with the two winners sharing first place.
All four contributor histories were present and final compositions replayed.
Both isolated clients reached the final awards; refreshing retrieved the same
persisted result. The live run used polling, because local SignalR is unconfigured.

At a 390px viewport the real voting page had no horizontal overflow. The temporary
viewport override was reset after checking it. Desktop and mobile visual previews
were also inspected during the run.
The local verification servers were stopped after the screenshots were saved;
restart them using the manual steps above to inspect the application interactively.

![Live desktop awards](screenshots/phase3-awards-desktop.jpg)

![Live mobile awards](screenshots/phase3-awards-mobile.jpg)

The machine's default Node 22.14 cannot load the installed jsdom/undici combination
(`createZstdDecompress` is missing). The full tests were run with a temporary Node
24 runtime rather than changing or disabling test dependencies. This is an
environment prerequisite for running the existing suite on this machine.

## Known limitations and outstanding deployment checks

- The deployed Function App health check succeeded, but its OpenAPI schema has no
  end-game routes. **This change was not deployed.** Execution against the deployed
  Function App remains outstanding until the normal review/deployment process.
- Actual Cosmos reads/writes were verified through the local Functions host.
  Live SignalR transport remains unverified in this run because its local
  connection string is absent. Event generation and existing reconnection logic
  have automated coverage; polling was verified live across authenticated clients.
- Shared audio starts are best-effort browser playback using a persisted timestamp
  and step offset. Each browser must first enable audio; this does not promise
  sample-accurate synchronization or stream audio between clients.
- New matches receive the new end-game state. Historical `finished` rooms from
  before this feature have no votes/results and are not automatically migrated or
  assigned invented scores. Start a new room to test the new ending.
- The existing lifecycle has no reset-in-place/play-again endpoint. Back to rooms
  uses the existing per-tab exit and room creation flow; completed cloud history remains.

## Exact future AI integration points

1. `backend/game/ending.py::begin_ending`: private `endgame.ai_evaluation` slot.
2. `backend/endgame_service.py::project_ending`: currently always returns null;
   connect validated per-chain evaluations here **only at the chosen reveal stage**.
   Never return prompts or evaluations of future tracks. An asynchronous evaluator
   must ETag-merge its result without replacing concurrent human submissions.
3. `backend/game/ending.py::calculate_results`: separate final AI result slot.
   Keep AI rankings separate from `best_tracks` and `fan_favourites`; persist any
   later AI publication separately without recalculating human awards.
4. `frontend/src/game/endgameTypes.ts::EndgameState`: replace the deliberate null
   contract with the agreed optional typed evaluation response.
5. `frontend/src/game/Endgame.tsx::AIPlaceholder`: the reveal/results reservation
   for semantic scores, explanations and closest guess; `Awards` has a separate
   Master Guesser reservation. These currently show only Coming soon / AI results
   not available yet. There are no invented scores, percentages or AI winners.

Human completion must never wait for evaluation. No AI work is implemented here.

## Suggested review groups / commit messages

No commits or pushes were made. Suggested groups:

1. `feat: add synchronised musical chain listening experience`
2. `feat: implement multiplayer guessing and prompt reveals`
3. `feat: implement dual voting and synchronised track progression`
4. `feat: add final music awards and multiplayer leaderboards`
5. `test: verify multiplayer reveal voting and leaderboard reliability`

These are review boundaries for the final integrated change; shared files contain
related hunks for more than one group.
