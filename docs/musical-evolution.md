# Musical evolution reveal

After the guesses are shown, the room watches the loop change version by version,
hears each saved version in full, reads commentary about every contribution, and
then sees the original prompt. This page covers the reveal, the AI analysis
behind it and the countdown used on every timed screen.

## What players see

`listening → guessing → guess_reveal → prompt_reveal → voting`

The reveal is the existing `prompt_reveal` stage. It has four parts:

1. **Intro**: a short cue with the contributor timeline.
2. **One stage for each version**: the complete saved loop plays while the score
   shows what is new, removed or changed in length. Commentary names the player.
3. **Finale**: the original prompt, the final loop with every note coloured by the
   player who first wrote it, and a numbered list of what each player did.
4. **Voting**: the same history becomes a private explorer. Each player can
   replay any version without affecting the room. The full story, as short points,
   is on the final results page.

Everyone sees the same stage. The host can press **Next** or **Skip to voting**.
A player who joins late or refreshes lands on the current stage. A pause by the
host keeps the room on its current stage (see [Pausing the timer](#pausing-the-timer)).

## How the shared reveal works

`backend/game/reveal.py` builds the whole schedule once, when the stage starts,
and stores it with the chain's endgame data. The current stage follows from the
server clock, so moving on needs no write, queue message or client request.

| Stage | Length |
| --- | --- |
| Intro | 4 s |
| Version | 2.2 s handover, then the fewest complete plays that last at least 8 s |
| Finale | 2.2 s handover, then the fewest complete plays that last at least 16 s |

A four-version chain takes about 65 to 70 seconds, depending on its tempos. The stage deadline is the end of the
schedule. Playback always ends at the end of the composition.

Compositions have 1 to 4 bars, and every version plays in full. At 120 BPM four bars
last 8 seconds, so the schedule is the same as for one bar. Only slow, long music
takes more time: four bars at 60 BPM last 16 seconds, and the slowest possible version
(four bars at 30 BPM) lasts 32 seconds. The host can still skip.

- Browsers estimate the server clock from `server_time` and start each version
  at its `play_at` time through the existing sequencer.
- The API returns only versions whose stage has started. The prompt, the story
  and later versions are absent from earlier responses, not just hidden.
- `reveal_next` includes the stage the host saw, so a double click moves one stage.
  It ends the current stage and keeps the length of the rest.
- A version without sound (muted, blocked or failed) still plays on screen.

## What is compared

`backend/musical_evolution.py` compares the saved patterns without AI. For each
version it records added, removed and lengthened notes, tempo, instruments that
join or leave, rhythm, density, pitch range and chords. Each fact has an ID such
as `v2.redraw.hihat`. For the final loop it records which version each note dates
back to.

Saved notes have no IDs. A note counts as the same note only when instrument, pitch
and start step match. The analysis therefore never says that a note "moved", only
that one left and another arrived. Schema 1.0 patterns use the same default
pitches as the player.

Compositions with several bars get two more facts: which bars changed since the version
before, and which bars repeat or differ inside a version. Positions name the bar and
the step inside it. One-bar games produce the same facts and AI input as before.

Voice recordings play in the reveal but are not analysed.

## AI commentary

```text
composing ends → one job for each chain → existing aijobs queue → worker
   → compare versions → score request → checks → (one correction) → prompt line
   → chain document → next reveal stage
```

- **Jobs start when composing ends**, so the first chain has at least the listening
  and guessing time before its reveal. The room document records that jobs were
  requested, and the job ID includes a hash of the music, so repeated requests do
  not create duplicate work.
- **The score request** contains the full score of every version, the measured
  facts and aliases (`P1`, `P2`). It has no names, IDs or prompt. Names are added
  after the checks.
- **The prompt line** is a second, small request with the prompt, the final score
  and the story. Its answer is optional.
- A normal chain therefore needs two calls, and three when the first answer needs
  a correction. Two AI requests are worth it because, in testing, commentary
  written with the prompt in view sometimes gave the prompt away before the
  finale, and Azure's content filter could block the whole analysis because of
  one player's prompt.

Every sentence is checked before players see it: cited evidence must exist, and
named instruments, pitches, counts, tempo and density directions must match the
measurements. Text that claims to hear the audio, insults a player, names a key
or gives a score is rejected. Rejected parts are requested once more, then
replaced by text written from the measured facts.

The screen labels the difference: **AI host, reading the score** or
**Straight from the score**.

### When AI is slow or unavailable

The reveal never waits. Commentary counts for a stage only if it was saved two
seconds before that stage starts, so every player sees the same text. Later
stages and voting pick up a late answer. Temporary failures use the queue's three
attempts. If all fail, a failure hook stores a fallback, including from the
poison queue.

A very dense chain (12 versions of four full bars) can exceed the shared 24,000-byte
request limit. It then gets the commentary written from the measured facts.

### Privacy

Prompts, scores, names and model output are never logged. The worker logs
`queue_job`, `ai_request` and `ai_fallback` lines with the label
`musical_evolution` (see [monitoring](monitoring.md)).

## Azure resources

Nothing new is needed. The feature uses the existing Function App, `aijobs` queue,
Cosmos containers, SignalR hub and `chaoscomposer-gpt` deployment. Results are
stored in the chain document as `evolution`. The room document gains
`endgame.evolution` and the reveal schedule. Older games without this data still open.

## AI evaluation

`backend/evaluation/evolution_chains.json` holds 14 synthetic chains with facts
worked out by hand, including subtle changes, unchanged versions, silence, chords,
two relay circles, old patterns and a prompt that tries to instruct the model.

```bash
cd backend
python evolution_benchmark.py                                  # simulated AI, free
python evolution_benchmark.py --live --cases dinosaur-tea      # real AI, five chains at most
```

| | Simulated AI | Live AI (`chaoscomposer-gpt`) |
| --- | --- | --- |
| Chains / versions | 14 / 50 | 4 / 16 |
| Errors in measured facts | 0 | 0 |
| Version commentary accepted | 50 of 50 | 15 of 16 |
| Stories accepted | 14 of 14 | 4 of 4 |
| Calls | 28 | 10 |
| Tokens | None | 12,038 in, 3,084 out |
| Time for each chain | Not meaningful | 7 to 10 s |

Both columns were measured with `evolution-v1`, which wrote longer stories. The current
`evolution-v2` asks for one short sentence for each point and a summary of a few words
for each version. A small live check of it on two chains accepted 8 of 8 versions and both
stories, with 5 calls.

The simulated run tests the comparison, checks and storage. It says nothing about
writing quality. Both result files are in `backend/evaluation`.

The live results are the final run. About 40 to 45 live calls were made in total
while the instructions and checks were improved. Reading those answers led to
these changes:

- Commentary gave the prompt away, so the prompt moved to its own request.
- The content filter rejected the chain with an instruction-like prompt. The
  separate request fixed this, and the final answers ignored the instruction.
- The model wrote that hi-hat hits "doubled" when they stayed at four, and called
  claps on beats 2 and 4 "off-beats". The facts and checks now cover both.

Known weaknesses:

- The checks cover specific kinds of claim, not every sentence. In the final run the
  model wrote that a bass line falls "between" the hi-hats when they coincide.
- We also ran the subtle `offbeat-hats` chain with measured facts but no score.
  On that chain the full score gave no clear improvement.
- Whether the commentary is funny is a judgement by the developer. No player
  study has been done.

## Countdown

`frontend/src/game/RoundTimer.tsx` is the only countdown in the game. It sits at
the top right of the page header while writing prompts, composing, listening,
guessing, revealing and voting, in both prompt modes. The ring empties and turns
from lime to amber at 40% and red at 15% of the time left.

It uses `round_started_at`, `round_deadline` and the server clock, so a wrong
computer clock does not matter. The server alone ends a round. Stage durations
did not change, apart from the reveal, which now follows its schedule. Screen readers
get one warning in the final part instead of every second.

### Pausing the timer

The host has a **Pause** button next to every countdown. It is meant for demos.

`POST /api/sessions/{code}/pause` with `{"paused": true}` or `{"paused": false}` needs
the host's `X-Player-Token`. Other players get 403, and 409 means no timer is running.

- `paused_at` in the room state is the moment of the pause. Deadlines, the shared
  playback and the reveal schedule all stand still at that time (`backend/game/pause.py`).
- Players can still submit. A round that everyone finishes during a pause moves on
  after the host resumes. **Next**, **Skip** and **Advance Game** also end the pause.
- Resuming moves the remaining times forward by the length of the pause.
- The timer that closes expired rooms ignores paused rooms.

## Design decisions

- **CSS animations, no animation library.** The browser's own animations cover the
  reveal and keep the download small. With reduced motion turned on, the playhead
  moves in steps and decorative motion stops.
- **One schedule instead of a message for each stage.** It survives missed SignalR
  messages and costs no writes.
- **Full versions, not differences.** Each stage plays the complete saved pattern
  with the normal sequencer.

## Tests

| Area | Files |
| --- | --- |
| Comparison | `backend/tests/test_musical_evolution.py` |
| AI request, checks and fallback | `backend/tests/test_evolution_analysis.py` |
| Schedule, privacy, jobs and host controls | `backend/tests/test_musical_reveal.py` |
| Benchmark | `backend/tests/test_evolution_benchmark.py` |
| Pause and awards show | `backend/tests/test_host_controls.py`, `frontend/src/game/Endgame.test.tsx` |
| Reveal and explorer | `frontend/src/game/reveal/reveal.test.tsx` |
| Countdown | `frontend/src/game/RoundTimer.test.tsx` |

Chrome was also run with up to four players against the real backend code, with
storage and AI replies simulated and SignalR off. The runs covered desktop, tablet
and mobile sizes, a clock seven seconds wrong, reduced motion, keyboard control,
late joining, refresh, and AI that was ready, late or failing. The first sound of
each stage started within 15 ms across three browsers on one computer. The target
is 250 ms. Separate devices and networks have not been measured.

## Check after deployment

1. Play one three-player game in each prompt mode, on at least two devices.
2. Confirm that everyone changes stage together and hears the same version. Record
   the audible difference between two devices next to each other.
3. In the browser's network panel, check that no `/endgame` response contains the
   prompt before the finale.
4. In Application Insights, find `queue_job job_type=musical_evolution` with
   `outcome=succeeded`, and compare `feature=musical_evolution` tokens with the
   table above.
5. Refresh one player during the reveal, and use **Next** and **Skip to voting** once.
