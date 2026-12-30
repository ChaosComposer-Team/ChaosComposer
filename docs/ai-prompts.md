# AI prompt ideas and secret challenges

`backend/ai_prompts.py` creates musical prompt ideas for two features:

| Feature | Caller | Result |
| --- | --- | --- |
| Prompt suggestions in player-created games | `POST /api/sessions/{code}/prompt-suggestions` | Three ideas for one player to choose from. |
| AI-hosted secret challenges | `start_session` via `get_secret_challenge_generator()` | One private prompt per chain. |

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
`422` invalid input, `429` rate limited (`5 / 30s` per player per instance, with
`Retry-After`), `503` game storage unavailable. An AI failure returns `200`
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

## Moderation

Every submitted prompt goes through `moderate_prompt` (`backend/prompt_moderation.py`),
including a chosen or edited suggestion.
Guidance, challenge themes and generated secret challenges are not sent to it.
They rely on the model instructions, output validation and Azure OpenAI's content
filter. The ready-made library is predefined text.

## Lifecycle notes (Paul)

- `StartGameRequest`, the host controls and the phase changes are unchanged.
- Starting an AI-hosted game now waits for one AI request, normally 1-6 seconds.
  With default settings, two consecutive timeouts can take about 31 seconds before the fallback.
- Two overlapping starts can each make an AI request. Only one can commit.
- `load_test.py` keeps using `default_secret_challenge_generator`, which makes no
  AI calls.

## Limits on use

Per-instance sliding-window rate limits (`5 / 30s` per player token hash) guard
`POST /prompts` and `POST /prompt-suggestions`, returning HTTP `429` with
`Retry-After`. Room membership, the 4-minute prompt phase and the "not yet
submitted" check further restrict callers. Global cross-instance quota enforcement
would require a shared store (e.g., Redis, APIM, or Front Door).

## Tests

`backend/tests/test_ai_prompts.py` and `frontend/src/game/PromptIdeas.test.tsx`
use mocked AI responses and run in the normal suites.
