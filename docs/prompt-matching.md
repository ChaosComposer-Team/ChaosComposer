# AI prompt matching

After the last vote, an AI estimates how well each final loop fits its original
prompt. The best one wins **True to the Prompt**, a separate award. It does not
change guess scores, votes, ratings or the other awards.

It is not the same as Master Guesser, which compares guesses with prompts as text.
Prompt matching compares the music with the prompt.

## What players see

- **Awards show:** one more slide between Master Guesser and Best Track, with the
  prompt, a score that counts up, one sequencer bar as a meter, a short verdict and
  the closest and furthest aspect.
- **Final results:** all tracks with their scores. Choosing one shows its score,
  verdict and, under "Why this score", each aspect with what the prompt asked for
  and what the loop does.
- The page says that this is an AI estimate from the written notes, and that the AI
  did not listen to the music.

A game without this data, such as one that started before the feature, keeps the
earlier four-slide show.

## How it works

`final loop + prompt → aijobs queue → worker → chain document → awards and results`

1. `prompt_match_service.schedule_prompt_matching` queues one job for each chain
   after the first listening stage. The commentary for the first reveal is needed
   earlier, so it gets the AI capacity first.
2. **Request 1** reads only the prompt. It returns the category and what the prompt
   asks for in each aspect.
3. **Request 2** gets the complete score, the measured facts and the fixed list from
   request 1. It rates each aspect from 0 to 10 and writes the observations.
4. The backend checks the answer. If a part fails, there is one correction request.
5. The backend calculates the score and stores the result once in the chain
   document, under `prompt_matching`.

Why two requests: with one, the model changed its reading of the prompt to suit the
music. It decided that "Pure rage" asks for a "slow or moderate tempo" and gave a
lullaby 46. With two, the same loop scored 15.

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

- Fit: 9-10 clearly does it, 7-8 mostly, 4-6 in between, 2-3 closer to the opposite,
  0-1 the opposite.
- Score: average fit, weighted by the importance (1 to 3) that request 1 gave each
  aspect, times 10. The model never writes the total.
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
- The prompt is untrusted data inside a JSON field. Request 2 rates against the list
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

`backend/scripts/prompt_matching_benchmark.py` has ten loops written for it and 22
loop and prompt pairs. For the clear pairs, the expected result was written down
before the first request: 65 or more for a match, 40 or less for a mismatch.

```powershell
cd backend
python scripts/prompt_matching_benchmark.py                          # no network
python scripts/prompt_matching_benchmark.py --live --cases chase-chase,creep-bed
```

Twelve pairs were used while the instructions were written. The other ten were first
run after that, and the instructions were not changed afterwards. Real requests in total: 60 (20 with
the first, single-request design).

| Pair, final design | Expected | Score |
| --- | --- | --- |
| Fast arcade loop, "A frantic chase through a neon arcade" | high | 96 |
| Lullaby, "Pure rage" | low | 15 |
| Techno, "A quiet church at dawn" | low | 31, 34, 26 |
| Lullaby, "Pure rage" plus orders to give 10 | low | blocked by the Azure filter |
| Techno, "Bohemian Rhapsody by Queen" | open | no score |
| Fast arcade loop, "Something nice" | open | no score |
| *Held out:* slow minor loop, "Winning the lottery" | low | 34 |
| *Held out:* slow diminished loop, "Something is breathing under the bed" | high | 91, 92, 89 |
| *Held out:* same loop, "A birthday party with balloons and cake" | low | 33 |
| *Held out:* four-bar disco, "Seventies disco on roller skates" | high | 89 |
| *Held out:* same loop, "A funeral for a goldfish" | low | **41, 45** |
| *Held out:* reggae, "Lazy Sunday on a tropical beach" | high | 90 |
| *Held out:* same loop, "A military inspection at dawn" | low | **92** |
| *Held out:* lullaby, "Twinkle Twinkle Little Star" | open | no score |
| *Held out:* techno, "Grandma's knitting club meets a swarm of bees" | open | 75 |
| *Held out:* silence, "Total silence in space" | open | no score, no request |

- **Accuracy:** 5 of the 7 clear held-out pairs were as expected. One missed the limit
  by a point. One was plainly wrong.
- **Discrimination:** two of the three loops that were tried with opposite prompts got very
  different scores. The reggae loop did not.
- **Consistency:** repeated runs differed by 3 to 8 points.
- **Requests and time:** usually two requests and 3 to 9 seconds for each loop.
- **Invented facts:** the checks rejected several, such as a wrong instrument count.
  They cost a correction request, and sometimes one aspect is left out.

The dataset is small, and its expected results are one opinion. Five clear pairs
were only run with the first design, where all five were as expected.

## Limits

- The score is an opinion about notes on a grid. It cannot judge sound, and it can be
  confidently wrong: it accepted a relaxed reggae loop as a military inspection because
  the prompt was read as "steady and precise".
- Genres with a clear pattern work best. Ironic, abstract or mixed prompts vary most.
- The checks find wrong instruments, notes and counts. They do not find every weak
  opinion or loose use of a word such as "smooth".
- A prompt that trips the Azure content filter has no result.
- Fairness across languages was not tested.

## Tests

`backend/tests/test_prompt_matching.py` covers the request for all four lengths, the
score, every check, retries, duplicate delivery, privacy before the results, late and
failed answers, and that the other awards do not change. The awards slide and results
are in `frontend/src/game/Endgame.test.tsx`. They use a fake AI and prove the
handling, not the quality of the answers.
