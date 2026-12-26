# AI prompt ideas and secret challenges

`backend/ai_prompts.py` creates musical prompt ideas for two features:

| Feature | Caller | Result |
| --- | --- | --- |
| Prompt suggestions in player-created games | `POST /api/sessions/{code}/prompt-suggestions` | Three ideas for one player to choose from. |
| AI-hosted secret challenges | `start_session` through the hook in [p2-contract.md](p2-contract.md) | One private prompt per chain. |

Both use the shared [AI service](ai-infrastructure.md), one output schema, one
validator and one library of ready-made prompts. Each makes a single structured
request, whatever the number of ideas. No new Azure settings are needed.

## Prompt suggestions API

Send `X-Player-Token` and a JSON body:

| Field | Values |
| --- | --- |
| `mode` | `random` (default) or `guided`. |
| `guidance` | 1-200 characters. Required for `guided`, not accepted for `random`. |
| `category` | `any` (default), `song`, `creative`, `genre`, `emotion` or `scenario`. |
| `exclude` | Up to three ideas just shown, to avoid repeats. |

```json
{"mode": "guided", "guidance": "something tropical and upbeat", "category": "any", "exclude": []}
```

```json
{
  "suggestions": [
    {"text": "Monkeys running a tropical beach bar", "category": "scenario"},
    {"text": "Sunny reggae on a lazy beach", "category": "genre"},
    {"text": "Three Little Birds by Bob Marley", "category": "song"}
  ],
  "source": "ai"
}
```

`source` is `ai` or `fallback`. The interface must not describe `fallback` ideas
as AI output. Requests change no game state. The player edits an idea and sends
it to `/prompts`, which applies the normal rules.

Errors: `401` invalid token, `403` not in the game roster, `404` unknown room,
`409` outside `prompt_submission`, after the deadline or after submitting,
`422` invalid input, `503` game storage unavailable. An AI failure returns `200`
with `source: "fallback"`.

## Secret challenges

`get_secret_challenge_generator()` returns `generate_secret_challenges(count, theme)`.
It returns `count` distinct prompts of up to 120 characters. `start_session` also
passes prompts already generated in the room, so that Play Again avoids them, and
the invocation ID for log correlation.

- Prompts are stored only in chain documents. The start response, room state and
  SignalR events never contain them. `/assignment` returns a prompt only to the
  chain's first composer, and only in round 1.
- Chain documents are saved before the room. Each start attempt uses its own chain
  IDs, `chain_{player_id}_{attempt}`, and the conditional room save commits one set.
  Without this, a retry after a failed save would hit the existing chain IDs and
  fail. An abandoned attempt can leave unused chain documents in the room's
  partition. The game never reads them as chains. Room cleanup should delete the
  whole partition.
- The generator does not report whether AI or the library was used, so the lobby
  says ready-made prompts may be used and the reveal credits "the game".

## Output checks and fallback

Guidance and themes are sent as JSON data, separate from the system instructions.
The model has no tools or game data. Each idea must be printable, at most 120
characters, distinct from the others and from excluded ideas, and in the requested
category. Songs must be in the form "Title by Artist". Titles and artists are not
checked against a music catalogue. The request asks for two spare ideas so that
one unusable idea does not waste the call.

Any `AIError` or too few usable ideas selects from the library in `ai_prompts.py`.
It matches category first, then words shared with the guidance. Every fallback
writes one log line and no prompt text:

```text
ai_fallback feature=prompt_suggestions|secret_challenges reason=<AIError code or invalid_output> correlation_id=<uuid>
```

The shared `ai_service.record_ai_fallback` helper writes it. AI requests carry the
same `feature` label and correlation ID, so both appear by feature in the
monitoring workbook. See [monitoring.md](monitoring.md).

## Moderation (Ayushi)

**Prompt moderation is not implemented.** `is_prompt_allowed(text)` in
`backend/prompt_moderation.py` currently allows everything. Only length checks,
the model instructions and Azure OpenAI's content filter apply. Manual prompts do
not pass through Azure OpenAI.

Implement that one function. These callers already use it:

| Text | When it returns `False` |
| --- | --- |
| Submitted prompt: manual, or an edited suggestion | `422 prompt_not_allowed`; the player can edit it. |
| Suggestion guidance and challenge theme | `422 prompt_not_allowed`; no AI call. |
| Every AI or ready-made idea, including secret challenges | The idea is dropped. |

It must return a bool and handle its own dependency failures. It runs once per
library entry (about 60) on each fallback, so check the library in advance or
cache the results if it makes a network call.

## Lifecycle notes (Paul)

- `StartGameRequest`, the host controls and the phase changes are unchanged.
- Starting an AI-hosted game now waits for one AI request, normally 1-6 seconds.
  With default settings, two consecutive timeouts can take about 31 seconds before the fallback.
- Two overlapping starts can each make an AI request. Only one can commit.
- `load_test.py` keeps using `default_secret_challenge_generator`, which makes no
  AI calls.

## Limits on use

There is no per-player rate limit. Room membership, the 60-second prompt phase and
the "not yet submitted" check restrict who can call the endpoint, and the page
sends one request at a time. A player could still script repeated requests during
that phase and use up the shared deployment quota. Other AI features would then
be throttled, and prompts would fall back to the library.

## Tests

`backend/tests/test_ai_prompts.py` and `frontend/src/game/PromptIdeas.test.tsx`
use mocked AI responses and run in the normal suites.
