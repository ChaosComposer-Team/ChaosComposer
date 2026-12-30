# AI prompt matching

After the last vote, an AI estimates how well each final loop fits its original
prompt. The best one wins **True to the Prompt**, a separate award. It does not
change guess scores, votes, ratings or the other awards.

It is not the same as Master Guesser, which compares guesses with prompts as text.
Prompt matching compares the music with the prompt.

## Turning it off

The host can switch **Musical Chain Prompt Matching** off in the lobby. It is on by default.

- `PUT /api/sessions/{code}/settings` with `{"prompt_matching": false}` saves it in the
  room. Only the host can call it, and only in the lobby. After the start it returns 409.
- The change raises the room version and sends the usual `roomChanged` message, so every
  player sees it. A start that was sent with the old setting is refused.
- When it is off, `schedule_prompt_matching` returns before it queues anything. The API then
  leaves the evaluations out and counts four award slides instead of five, so the page has
  nothing to show or wait for.
- Musical evolution, Master Guesser, votes, ratings and the other awards do not depend on it.
- "Play again" keeps the setting. Rooms from before it count as on.

Checked on Azure on 29 December 2026 with three browsers: the other players saw a change
within 0.4 seconds over SignalR. One game with it on had five award slides and three scores.
The next game in the same room, with it off, had four slides, no matching jobs and no trace
of the feature, while musical evolution and Master Guesser still worked.

## What players see

- **Awards show:** one more slide between Master Guesser and Best Track, with the
  prompt, a score that counts up, one sequencer bar as a meter, a short verdict and
  the closest and furthest aspect.
- **Final results:** all tracks with their scores. Choosing one shows its score,
  verdict and, under "Why this score", each aspect with what the prompt asked for
  and what the loop does.
- The page says that this is an AI estimate from the written notes, and that the AI
  did not listen to the music.

A game without this data, because the host turned it off or it started before the
feature, keeps the earlier four-slide show.

## How it works

`final loop + prompt → ai-evaluation-jobs queue → worker → chain document → awards and results`

1. `prompt_match_service.schedule_prompt_matching` queues one job for each chain
   after the first listening stage. The commentary for the first reveal is needed
   earlier, so it gets the AI capacity first.
2. **Request 1** reads only the prompt. It returns the category, one scene and its mood
   (two for a prompt such as "a space lullaby that turns into a rave"), and what the
   prompt asks for in each aspect.
3. **Request 2** is a line-up. It gets the score and nine or ten short scenes, and
   rates how well each one suits the loop. The prompt's scene is hidden among eight
   general ones, so the model does not know which one matters.
4. **Request 3** gets the score, the measured facts, the list from request 1 and the
   line-up result. It rates each aspect from 0 to 10 and writes the observations.
5. The backend checks the answer. If a part fails, there is one correction request.
6. The backend calculates the score and stores the result once in the chain
   document, under `prompt_matching`.

Why the prompt is read alone: with one request, the model changed its reading to suit
the music. It decided that "Pure rage" asks for a "slow or moderate tempo" and gave a
lullaby 46.

Why there is a line-up: a model that knows the prompt finds reasons to agree with it.
It accepted a relaxed reggae loop as a military inspection (92), because both are
"steady". Without knowing the prompt, it prefers "resting in the shade on a hot day".
The line-up alone was too blunt, so both views have to agree.

The feature uses the existing AI service, `gpt-4.1-mini` deployment, queue, worker
and Cosmos containers. It needs no new Azure resource or setting.

### Rubric

| Aspect | Judged from |
| --- | --- |
| Pace | tempo and how busy the loop is |
| Rhythm | placement, repetition, syncopation |
| Melody | direction, leaps, register, note lengths |
| Harmony | chords that one instrument starts together |
| Instruments (`texture`) | parts, layers and space |
| Overall feel (`feel`) | style and mood of the whole loop, limited by the line-up |

- Fit: 9-10 clearly does it, 7-8 mostly, 4-6 in between, 2-3 closer to the opposite,
  0-1 the opposite.
- **Score:** the overall feel counts for half. The other half is shared by the musical
  aspects, weighted by the importance (1 to 3) from request 1. Each fit becomes a
  credit from 8 to 100 (`CREDIT`) that is low for anything below 6, and the score is
  the weighted geometric mean. One strong contradiction therefore costs more than
  several general similarities can win back. The model never writes the total.
- **Line-up limit:** the feel can be at most twice the line-up rating minus 4, so 7 or
  more sets no limit. It loses 2 more if another scene suits the loop 4 points better.
- **Little evidence:** with fewer than three musical aspects or eight notes and hits,
  the score stops at 70.
- **Verdict:** if the line-up lowers the feel by 3 or more, the model's verdict no
  longer agrees with the score. A fixed sentence about the ratings replaces it.
- Emotions, genres, themes and scenarios use the same rubric. The category only
  changes how the prompt is read.
- **Songs and artists:** the AI cannot recognise a song from notes, so it may only
  use a mood or style that the prompt itself describes. "Bohemian Rhapsody" alone
  gets no score.
- **Award:** at least 50 points and three rated aspects. Equal scores share it. No
  winner is announced while a result is missing.

### When there is no score

| Case | Shown |
| --- | --- |
| Silent loop, or fewer than four notes and hits | reason, no AI request |
| Song title, or a prompt that fits almost any loop | reason, one request |
| Filter, invalid answer, or three failed attempts | unavailable |
| Not finished yet | still reading; appears without a reload, unavailable after 5 minutes |

There is never a replacement score. The game does not wait for any of this.

### Checks

- Facts such as tempo, density, pitch range, melody direction and plain triads are
  measured in code (`prompt_matching.measure`) and sent with ids. Every observation
  must refer to one.
- Text is rejected if it names an absent instrument or note, a wrong count, bar or
  beat, a chord type that is not there, a key, syncopation or a climbing line without
  one, a known song, or anything heard. These checks reuse `evolution_analysis.py`.
- The prompt is untrusted data inside a JSON field. Request 3 rates against the list
  from request 1, not against instructions in the prompt.
- Recordings are not sent. If a loop has any, the result says that they were not
  assessed.

### Privacy and repeated requests

- The API returns evaluations only in the `finished` stage. Before that, ratings
  could be influenced and later prompts would leak.
- The room is claimed with a conditional write, job ids are deduplicated, and the
  first stored result for a chain revision wins. Refreshing never asks the AI again.
- Logs use the label `prompt_matching` (AI calls and fallbacks) and
  `job_type=prompt_matching` (queue). They contain no prompt, music or score.

## Evaluation

`backend/scripts/prompt_matching_benchmark.py` has 21 loops written for it and 37 loop
and prompt pairs. 30 have a target range. The ranges are opinions, so "in range" means
agreement with a person, not a measured truth. They were fixed before the first request.

```powershell
cd backend
python scripts/prompt_matching_benchmark.py                          # no network
python scripts/prompt_matching_benchmark.py --live --set held_out
```

- **Calibration (11):** reviewed by a team member after the first version.
- **Development (8):** new, and also used while the method was improved.
- **Held out (11, and one that is too open to score):** new, and first run after the
  last change to the instructions and the formula.

| First version → now | In range | Serious errors | Mean distance from the middle of the range | Mean score, matches | Mean score, mismatches |
| --- | --- | --- | --- | --- | --- |
| Calibration (11) | 5 → 9 | 1 → 0 | 16.6 → 5.5 | 92 → 92 | 41 → 17 |
| Development (8) | 4 → 3 | 1 → 1 | 22.9 → 17.3 | 86 → 85 | 58 → 48 |
| **Held out (11)** | **4 → 7** | **2 → 0** | **22.0 → 11.4** | **89 → 86** | **51 → 27** |
| All (30) | 13 → 19 | 4 → 1 | 20.3 → 10.8 | 89 → 88 | 48 → 28 |

A serious error is a mismatch with 50 or more, or a match below 50. "Match" means a
range that starts at 75 or higher, "mismatch" one that ends at 40 or lower.

- **What improved:** clear mismatches. Reggae as a military inspection went from 92 to
  34, bossa nova as a battlefield storm from 80 to 46, funk as marching robots from 85
  to 45. Clear matches kept their scores.
- **What did not:** a slow hip-hop loop as "A royal wedding procession" got 86 (80
  before). In the line-up the same loop got 2 or 3 for that scene in earlier runs, and 7
  in this one. "A detective sneaking through a jazz club" rose from 92 to 97, above its
  range of 45 to 75.
- **Consistency:** six pairs were run three or four times. Four of them varied by 7 points or
  less. The two borderline ones varied a lot: 27 to 64 and 22 to 49.
- **Cost:** 3.2 requests, about 4,750 input and 570 output tokens for each loop, about
  twice the first version. The median time stayed at 7 seconds.
- **Unsupported statements:** the checks removed one aspect in 4 of 30 loops because of
  a wrong count or beat. Looser claims still get through, such as calling plain major and
  minor chords "dissonant".
- **Real requests:** 60 for the first version and 573 for this one, including the
  designs that were rejected and the comparison runs.

Three designs were tried and rejected: asking for an overall feel directly (still
fooled by the prompt), comparing two written descriptions (a real march got 40), and
the line-up alone (it lowered several true matches).

## Limits

- The score is an opinion about notes on a grid. It cannot judge sound, and it can be
  confidently wrong: it accepted a slow hip-hop loop as a royal wedding procession.
- One result is one opinion. A borderline pair can change by 30 points or more in another run,
  so small differences between two tracks mean little.
- Genres with a clear pattern work best. Ironic, abstract or mixed prompts vary most.
- The checks find wrong instruments, notes and counts. They do not find every weak
  opinion or loose use of a word such as "smooth".
- A prompt that trips the Azure content filter has no result.
- Fairness across languages was not tested.

## Tests

`backend/tests/test_prompt_matching.py` covers the request for all four lengths, the
score, every check, retries, duplicate delivery, privacy before the results, late and
failed answers, that the other awards do not change, and a complete game with the setting
off. `test_player_join.py` covers who can change the setting and when. The awards slide and results
are in `frontend/src/game/Endgame.test.tsx`. They use a fake AI and prove the
handling, not the quality of the answers.
