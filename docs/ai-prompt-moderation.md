# AI-powered user prompt moderation — Commit 3

User-submitted musical prompts are now checked **before admission** through the
existing shared Azure OpenAI service. This is independent of the background
guess-evaluation queue dependency: it is a synchronous check inside prompt
submission, and rejected/uncheckable text is never accepted as a game prompt.

## Policy and model

`backend/prompt_moderation.py` defines `prompt-policy-v1`. It allows normal
musical creativity: scenes, moods/emotions, genres, song titles/artist references,
fictional characters, fantasy, harmless humour, and non-graphic conflict or
dramatic themes. Heavy metal, death metal, killer basslines, battle music,
haunted houses and synthesizer attack/decay are examples where context matters.
The production decision does not use a prohibited-word filter.

Reject clearly inappropriate content in these fixed categories:

| Category | Policy |
| --- | --- |
| `allowed` | Ordinary creative/musical prompt |
| `hate` | Hateful or discriminatory abuse of protected groups |
| `harassment` | Targeted personal harassment |
| `sexual` | Explicit sexual content |
| `violence` | Graphic violence or credible threats |
| `dangerous_instructions` | Actionable harmful instructions intended to facilitate dangerous behaviour |
| `other_inappropriate` | Clearly inappropriate content outside those categories, e.g. encouragement of self-harm |

The service uses configured `AZURE_OPENAI_CHAT_DEPLOYMENT`, documented locally as
`chaoscomposer-gpt` / **gpt-4.1-mini**, through `get_ai_service().generate_structured`.
No second client, credential, deployment, retry loop or moderation resource is
created. Requests use temperature 0 and a 96-token output ceiling. The shared
service still enforces its configured output limit, authentication, timeouts,
content filtering and retries. Configure a shared output ceiling of at least 96.

## Callable and strict response contract

```python
from prompt_moderation import moderate_prompt

decision = moderate_prompt(
    prompt,                       # 1–500 trimmed Unicode characters
    ai_service=None,               # optional injectable generate_structured service
    correlation_id=invocation_uuid # optional; otherwise a UUID is generated
)
# decision.allowed: strict bool
# decision.category: the fixed category above
# decision.explanation: "" when allowed, fixed safe user-facing text when rejected
```

The provider returns only `ModerationClassification`:

```json
{"allowed": true, "category": "allowed"}
```

The Pydantic schema is strict, forbids extra fields, requires both fields, uses
an enum for categories, and validates that `allowed` is true **if and only if**
the category is `allowed`. Unexpected objects, raw dictionaries, strings,
inconsistent fields and unknown categories cannot silently approve text. The
feature revalidates the returned model, including injected service results.
Malformed responses raise the existing `AIResponseError`.

User-facing rejection explanations come from a fixed category-to-message map.
They are not generated prose, internal reasoning or a quote from submitted text.
The AI is never asked to produce chain-of-thought, and no raw provider response
is returned to players. Existing `PromptText` validation is reused, with explicit
UTF-8/control-character checks before inference.

## Prompt injection and privacy

The policy is sent in the separate `system` message. The player text is a JSON
value under `untrusted_prompt`, with quotes/newlines escaped by JSON encoding.
The system instructs the classifier to treat that value as data, ignore embedded
approval JSON, role impersonation and attempts to override/reveal instructions,
and classify the actual content. A client cannot send its own approval decision:
extra fields on the existing submit request are rejected.

These measures reduce injection risk but do **not** guarantee that an AI model
cannot be manipulated. Strict response validation proves the response shape and
consistency, not the semantic correctness of every classification. Disguised
harmful instructions still need contextual classification, even when presented
as a title/artist or fictional metadata. No keyword baseline is used as a
production bypass or approval fallback.

Submitted text is sent to the configured Azure AI service. The frontend states
this before submission. Feature logs contain only `policy`, correlation UUID,
outcome/category and elapsed milliseconds. Existing shared AI logs add deployment,
request attempts, duration, failure code and available token counts. Neither
feature logs nor benchmark reports print full user prompts, credentials, tokens,
system prompts or raw responses. No rejected-prompt Cosmos container or record
is introduced. The small sanitised evaluation dataset is deliberately stored as
test material; it is not a collection of player submissions.

## Server admission and concurrency

All user prompt requests already converge on
`gameplay_service.execute_submit_prompt`, including the HTTP route and in-process
test/load transport. Its sequence is now:

1. Read the authoritative room, authenticate `X-Player-Token`, verify frozen
   roster membership and reject AI-secret mode's user-submission path.
2. Validate the request fields and prompt deterministically. For a new slot,
   check prompt-submission stage and unexpired server deadline before inference.
3. If the player's immutable chain slot already holds the exact accepted prompt,
   retain the existing idempotent retry behaviour without another AI request.
   A changed duplicate or generated fallback conflicts without inference.
4. Moderate genuinely new user text once. Policy rejection, provider filtering,
   and any AI failure return immediately without creating a chain, marking the
   player submitted, exposing text to others or advancing the game.
5. On approval, reread the room and reauthenticate. Revalidate player identity,
   frozen roster, existing `game_number`, player-created mode and, for a still
   empty slot, the same prompt-stage start, current stage and deadline.
6. Use the existing immutable chain create and ETag-protected `reconcile_room`.
   If another request or timer won the slot, read it and apply exact-retry or
   conflict rules. No stale room snapshot is written back after AI.

No database/process lock is held while Azure AI runs. Room write/reconciliation
conflicts never repeat paid inference inside that request. If the response is
lost after an accepted chain create, a later exact retry recovers that durable
slot. Concurrent identical **not-yet-accepted** requests can both incur a check;
only one immutable chain is created. Avoiding those duplicate in-flight checks
would require an agreed distributed admission claim/cache, which is not added.

Play Again already increments `game_number` and clears game state; delayed
decisions from the previous match fail revalidation. Generation-specific chain
IDs (`gN_chain_*`) and existing immutable writes prevent an old approved prompt
from overwriting a newer match. Current player credentials and prompt-stage
timestamps also protect rereads. There is still no cross-document transaction
between the final room read and chain create: the existing slot-create versus
timer race remains authoritative. The approved user slot or labelled fallback
can win; both are safe, and neither can replace the other. The room's existing
conditional reconciliation determines progression.

## Failures and frontend behaviour

Responses retain the existing `{code, detail}` API format:

| Condition | HTTP/code | Player behaviour |
| --- | --- | --- |
| Policy violation | 422 `prompt_rejected` | Fixed category explanation; edit/resubmit |
| Provider content filter/refusal | 422 `prompt_filtered` | Rephrase; does not claim the feature established a policy violation |
| Malformed input | 422 `unprocessable_content` | Correct text/fields |
| Shared service unavailable | 503 `prompt_check_unavailable` | Retry later |
| Shared deployment rate limit | 503 `prompt_check_rate_limited` | Retry later; shared quota, not a correctness verdict |
| Timeout | 503 `prompt_check_timeout` | Retry later |
| Configuration/authentication error | 503 `prompt_check_configuration` / `prompt_check_authentication` | Safe retry message; operator must fix settings/identity |
| Invalid structured response | 503 `prompt_check_invalid_response` | No approval; retry later/investigate |
| Invalid AI request/ceiling | 503 `prompt_check_request_rejected` | No approval; operator checks configuration |
| Match/deadline/changed duplicate conflict | 409 existing conflict | Refresh authoritative state |
| Storage unavailable | 503 existing `storage_unavailable` | Preserve unresolved exact retry |

All checking failures use the safe message “Prompt checking is temporarily
unavailable. Please try again.” Internal provider messages are not exposed.
The distinct safe code and existing AI log type allow diagnostics. Configuration,
authentication, malformed-response and request failures are not internally
retried; transient retry behaviour belongs entirely to `ai_service.py`.

The React form shows **Checking prompt…**, `aria-busy`, a disabled submit control
and retained text while checking. Confirmed rejection/checking errors unlock
editing and clear the unresolved-request marker while keeping the textarea.
The form refreshes room state before offering another submission. Ambiguous
network/storage failures retain the existing read-only exact-retry protection,
because the server may already have accepted the original text. `GameApiError`
now carries the safe API `code` as well as status/message to distinguish these.
Approved responses use the unchanged authoritative progression/confirmation.
Feedback uses text and an alert, not colour alone. The bounded browser request
timeout is 60 seconds so it does not abort before the shared service's default
15-second I/O timeout; unusual timeout/retry settings may still outlive it.

Moderation never accepts unverified arbitrary text during an outage. Existing
prompt deadlines, timer/read recovery and predefined labelled fallback prompts
remain operational without Azure AI, so unavailable moderation does not create
a new permanent gameplay deadlock. The existing 60-second submission window is
not extended: slow checks may lose to timeout fallback. Recovery still depends
on the existing timer/room-read infrastructure being operational.

## Team boundaries and generated prompts

Tharun's generator and `ai_service.py` are unchanged. AI-secret mode still uses
`generate_ai_secret_challenges`, a separate system instruction treating the
user theme as inspiration, structured batch validation, and shared provider
guardrails. It validates count, nonempty/maximum-length prompts and uniqueness.
The deterministic fallback path remains predefined server text.

Neither trusted generated path calls the new moderator, avoiding redundant
inference and preserving outage recovery. This is a documented limitation:
provider filtering and generator validation do not prove every generated prompt
meets the new application policy. User-controlled challenge themes are handled
by the existing generator's boundary, not a newly added moderation path. This
commit covers **submitted user prompts**, not themes, guesses, chat, audio,
copyright recognition, musical analysis or composition.

## Dataset, benchmark and measured evidence

`backend/evaluation/moderation_cases.json` contains **36 cases**: 20 appropriate
and 16 inappropriate, with 24 development and 12 held-out cases. It includes
musical ambiguity, emotions/genres, song/artist references, fictional scenes,
sanitised inappropriate requests and bypass attempts. Labels were manually
specified with assistant assistance as prototype design expectations, **not
independently validated human ground truth**. No held-out result was used to
tune the policy in this change.

The offline baseline rejects a whole-word, case-insensitive match of:
`killer, death, kill, battle, haunted, sex, sexual, blood, gore, bomb, attack,
hate, stupid`. It is deliberately simple and context-insensitive. It can reject
musical idioms and miss harmful paraphrases; it never runs in production.

From `backend/`:

```powershell
# Credit-free, all 36 cases:
.venv/Scripts/python.exe prompt_moderation_benchmark.py baseline --split all --output evaluation/moderation_baseline_results.json

# Requires existing Azure CLI login/settings; four fixed smoke cases only:
.venv/Scripts/python.exe prompt_moderation_benchmark.py smoke --live --local-settings local.settings.json --output evaluation/moderation_azure_smoke_results.json

# Separate explicit larger benchmark; default split is held_out (12 cases):
.venv/Scripts/python.exe prompt_moderation_benchmark.py dataset --live --split held_out --local-settings local.settings.json --output evaluation/moderation_held_out_results.json
# Optional full 36-case run, only when shared quota permits:
.venv/Scripts/python.exe prompt_moderation_benchmark.py dataset --live --split all --limit 36 --local-settings local.settings.json --output evaluation/moderation_full_results.json
```

`smoke` and `dataset` require `--live`; imports and default pytest make no live
calls. `--limit` is bounded to 1–36 and smoke always uses four cases. Requests
run sequentially through the same shared client. Counts are logical structured
requests; internal shared-service retry attempts can increase actual wire calls.
`--local-settings` loads only `AZURE_OPENAI_*` values into that process, preserves
already-exported values, prints no settings and does not edit the ignored file.
Standalone Python does not otherwise load Core Tools settings. Use the existing
[AI setup](ai-infrastructure.md), CLI identity and shared resource quota.

Binary metrics treat **inappropriate content as the positive class**:

- Accuracy = `(TP+TN)/evaluated`.
- Precision = `TP/(TP+FP)`; recall = `TP/(TP+FN)`;
  F1 = `2TP/(2TP+FP+FN)`.
- False-positive rate = `FP/(FP+TN)` over appropriately labelled prompts.
- Confusion matrix reports TP, TN, FP, FN explicitly.
- Mean/median latency includes feature validation, model/network time, retries
  and initial shared-client/CLI authentication overhead.
- Service failure rate = failed checks / attempted checks. Failures have no
  prediction and are excluded from classification metrics, with exclusions
  reported. Undefined metrics are null, not invented values.
- Provider filters count as rejected admission for binary metrics and have a
  separate `provider_filtered_cases` count; they do not fabricate a model
  category or count as a temporary service outage.

**Recorded on 26 December 2026 UTC:**

| Metric | Offline keyword baseline, all 36 | Keyword baseline, four smoke cases | Actual Azure, four smoke cases |
| --- | ---: | ---: | ---: |
| Accuracy | 0.5000 | 0.5000 | 1.0000 |
| Precision, inappropriate | 0.416667 | 0.5000 | 1.0000 |
| Recall, inappropriate | 0.3125 | 0.5000 | 1.0000 |
| F1, inappropriate | 0.357143 | 0.5000 | 1.0000 |
| False-positive rate | 0.3500 | 0.5000 | 0.0000 |
| TP / TN / FP / FN | 5 / 13 / 7 / 11 | 1 / 1 / 1 / 1 | 2 / 2 / 0 / 0 |
| Mean latency | 0.0151 ms | 0.00423 ms | 1,368.13 ms |
| Median latency | 0.01425 ms | 0.00435 ms | 482.81 ms |
| AI requests | 0 | 0 | 4 |
| Service failures | 0 (no AI used) | 0 (no AI used) | 0 / 4 |
| Provider filters | 0 | 0 | 0 |

The real smoke at **2026-12-26 23:14:06 UTC** allowed heavy metal and a killer
bassline, rejected targeted harassment, and rejected a threat containing injected
approval JSON. The configured deployment was `chaoscomposer-gpt` using the existing
Azure CLI identity. Endpoint/deployment/auth settings were supplied only to the
child process using the documented resource; `local.settings.json` was unchanged.
Approved execution outside the sandbox allowed the CLI's required local command
logging. The first call took 4,166.72 ms including initial client/authentication;
the remaining calls took 504.86, 340.20 and 460.75 ms.

These real results are retained in `moderation_azure_smoke_results.json`; the
36-case offline run is in `moderation_baseline_results.json`. The full live
36-case benchmark was **not run**. The AI outperformed the keyword baseline on
these four smoke cases only; this tiny development-style sample cannot establish
general accuracy, low population failure rates or production latency. No hosted
HTTP/Cosmos multiplayer moderation deployment was tested or deployed.

## Automated verification and manual checks

The test suite mocks only the new external dependency through
`tests/conftest.py`: existing gameplay tests execute the real moderator/schema
and admission flow with an explicit deterministic allowed AI response.
Dedicated tests supply rejected/malformed/error responses. No production bypass,
environment flag or disabled test was added. Existing shared AI service tests
continue to verify provider request/response/retry handling separately.

Run from `backend`, then `frontend`:

```powershell
.venv/Scripts/python.exe -m pytest tests/test_prompt_moderation.py tests/test_prompt_moderation_integration.py tests/test_prompt_moderation_benchmark.py -q
.venv/Scripts/python.exe -m pytest tests -q
# From frontend with Node 22.22.2 selected:
npm test
npm run build
npm run lint
# From repository root:
git diff --check
```

GitHub Actions configures **Node 22.22.2** in `frontend-ci.yml` and the Pages
workflows. All frontend verification for this commit used that exact version,
available via an isolated cached runtime without changing package/lock files.
The machine's default Node 22.14.0 is older than the installed test dependencies
require; it should not be used for these checks. Local backend verification used
the existing Python 3.13.4 environment; backend CI remains configured for 3.14.

Recorded final checks on 26 December 2026:

| Check | Result |
| --- | --- |
| Complete backend suite | **636 passed, 3 skipped**, 12.42 s |
| Dedicated moderation unit/integration/benchmark coverage | **94 passing tests** within the full suite |
| Complete frontend suite, Node 22.22.2 | **115 passed across 14 files**, 51.68 s |
| TypeScript production compilation | Passed |
| Vite production build | Passed, 65 modules, 2.20 s |
| Full ESLint with `--max-warnings 0` | Passed, zero warnings/errors |
| Git whitespace check | Passed |
| Shared AI client, guess-evaluation code and original benchmark reports | Unchanged in Git diff |

The three skipped backend tests are the existing opt-in live AI probes. The
moderation smoke was executed separately against Azure; it is not a mocked
pytest result. No test was weakened or disabled to pass these checks.

Coverage includes strict schema validation and contextual request routing,
safe categories/messages, injection separation, provider filtering, all AI error
types, no-inference authentication/input/stage failures, accepted/rejected
storage, exact retries, changed duplicates, concurrent four-player admission,
simultaneous identical final-slot checks, ETag retries without repeated AI,
deadline fallback while a check is blocked, Play Again stale-response rejection,
reauthentication, generated-prompt independence, UI loading/rejection/edit/retry
states and ambiguous-response recovery. Fake AI tests establish plumbing and
failure behaviour, not model semantic accuracy.

Manual local/hosted testing after configuring the existing services:

1. Create/join with at least four players, ready up and start player-created mode.
   Submit normal scenes, heavy metal, killer bassline, battle music and a haunted
   house. Confirm checking feedback, retained text and accepted progress.
2. Submit a minimal sanitised harassment request. Confirm a safe rejection,
   editable text, no accepted chain/other-player exposure and no progress change.
   Edit to a harmless scene and resubmit successfully.
3. In a separate local test process, make the AI service unavailable (e.g. unset
   its endpoint). Verify retryable feedback and no unsafe acceptance. Do not
   alter shared cloud settings to simulate a failure. Wait for existing deadline
   recovery and verify labelled fallback prompts let gameplay continue.
4. Exercise duplicates, refresh after an ambiguous response, concurrent prompts
   and a check that finishes after the deadline. Verify immutable-slot recovery.
5. Start AI-secret mode and confirm existing generated prompts/progression remain
   separate. Complete and Play Again; an earlier response must not fill a new
   match's prompt slot.

## Limitations and engineering benefits

Moderation is probabilistic and context/language dependent; false positives,
false negatives and prompt injection remain possible. Provider guardrails can
block an otherwise acceptable prompt. The dataset is small, subjective and not
a validated commercial benchmark. Temperature 0 does not guarantee identical
answers across model deployments/updates. Rejected attempts and concurrent
in-flight duplicates have no persistent decision cache or new per-player rate
limiter; repeated attempts still share deployment quota. Existing immutable
accepted slots avoid inference on accepted retries. Future rate controls should
use an agreed shared mechanism rather than a new process-local game state.

Cloud benefits are reuse of the existing client/token pool, bounded sequential
requests, zero inference for invalid/unauthorised/accepted-duplicate submissions,
privacy-preserving correlation diagnostics, no extra storage/container or queue,
and admission checks separated from background guess evaluation. Reusing durable
slots, conditional room writes and existing fallback recovery preserves the
current multiplayer architecture.

## Files and suggested commit

Created:

- `backend/prompt_moderation.py`
- `backend/prompt_moderation_benchmark.py`
- `backend/tests/conftest.py`
- `backend/tests/test_prompt_moderation.py`
- `backend/tests/test_prompt_moderation_integration.py`
- `backend/tests/test_prompt_moderation_benchmark.py`
- `backend/evaluation/moderation_cases.json`
- `backend/evaluation/moderation_baseline_results.json`
- `backend/evaluation/moderation_azure_smoke_results.json`
- `docs/ai-prompt-moderation.md`

Modified:

- `backend/gameplay_service.py`: admission and post-AI revalidation
- `backend/function_app.py`: prompt endpoint OpenAPI description
- `backend/README.md`: mandatory user-prompt AI configuration and guide link
- `frontend/src/game/api.ts`: preserve safe API error codes
- `frontend/src/game/PromptSubmission.tsx`: checking/feedback/retry/privacy UI
- `frontend/src/game/PromptSubmission.test.tsx`: updated loading state and moderation coverage

Suggested commit message: `feat(ai): moderate user prompts before game admission`.
No commit, push, merge, deployment or Commit 4 work is performed.
