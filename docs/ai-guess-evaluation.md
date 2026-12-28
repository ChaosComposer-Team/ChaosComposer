# AI guess evaluation — Phase 3

`backend/guess_evaluation.py` is a synchronous, independent evaluator for one
completed chain. It imports the existing Pydantic contracts and shared AI service,
with no HTTP, Cosmos, SignalR, queue or frontend dependency. Commit 2 adds
feature adapters, reveal-gated projections and UI consumers around it; see
[the integration/dependency handover](ai-endgame-integration.md). The shared
queue infrastructure is unavailable, so no automatic asynchronous execution is
connected yet. Existing private guessing and human voting remain independent.

## Existing data and integration boundary

- Chains store unrestricted `original_prompt` strings, not typed song metadata.
  `models.PromptText` limits both prompts and accepted guesses to 1–500 trimmed
  characters. No prompt schema change was needed.
- The private room document stores guesses at
  `endgame.tracks[chain_id].guesses` as `{player_id: text}`. IDs come from the
  authenticated frozen roster, not a player-supplied identity.
- `game.ending.guessers(game, chain_id)` excludes prompt owners and round-one
  assignees using `prompt_chain_ids` and `initial_assignments`. The future worker
  must reuse that function on authoritative persisted state. The evaluator
  accepts **only the already-filtered eligible mapping** and does not accept or
  interpret frontend eligibility flags.
- Before prompt reveal, `ai_evaluation` remains null. Afterwards it exposes a
  validated chain status/results view; finished responses calculate the separate
  Master Guesser summary from current feature records. With no queue producer
  connected, the ordinary gameplay status is `not_requested`.

## Callable and serialisation contract for Earl

```python
from game.ending import guessers
from guess_evaluation import evaluate_chain_guesses

# Future worker: load a trusted, stable game/chain snapshot first.
eligible = set(guessers(game, chain_id))
submitted = game.endgame["tracks"][chain_id]["guesses"]
report = evaluate_chain_guesses(
    chain["original_prompt"],
    {pid: text for pid, text in submitted.items() if pid in eligible},
    # Optional ai_service=get_ai_service(); omitted means lazy shared-service use.
    prompt_type=None,  # Default semantic mode; choose song only by trusted convention.
    correlation_id=invocation_uuid,
    room_id=game.id,
    match_id=match_id,
    chain_id=chain_id,
    evaluation_job_id=job_id,
)
payload = report.model_dump(mode="json")
```

Exact signature:

```python
evaluate_chain_guesses(
    original_prompt: str,
    guesses: Mapping[str, str],
    ai_service: EmbeddingService | None = None,
    *,
    prompt_type: Literal["semantic", "song"] | None = None,
    correlation_id: str | UUID | None = None,
    thresholds: ScoringThresholds | None = None,
    room_id: str | None = None,
    match_id: str | None = None,
    chain_id: str | None = None,
    evaluation_job_id: str | None = None,
) -> ChainEvaluation
```

The report contains `scoring_version: "guess-v3"`, resolved `prompt_type`, the
threshold snapshot, correlation UUID, the four optional context IDs, `results`
and `diagnostics`. Context IDs are opaque caller identifiers. `match_id` is a
future caller-owned identifier, not a new game-state field. Use a UUID for
`correlation_id`; if omitted the evaluator creates one for all requests in that
operation. A queue job ID need not itself be a UUID if the invocation UUID is
used for correlation.

Each result contains:

| Field | Contract |
| --- | --- |
| `player_id`, `guess` | Eligible persisted player ID and trimmed submitted text |
| `score` | Finite unrounded float, 0–100 game points, not a probability |
| `classification` | `exact_match`, `very_close`, `related`, `weakly_related`, `unrelated` |
| `evaluation_method` | `exact_match`, `song_match`, `embedding_cosine` |
| `raw_similarity` | Actual finite cosine in [-1, 1], or null for deterministic matching |
| `rank` | Joint competition rank, e.g. 1, 1, 3 |
| `explanation` | The matching rule used, or measured cosine and threshold interpretation |

`diagnostics` contains `embedding_requests` and `duration_ms`. JSON has no vectors,
original secret prompt, credentials or token material. Guesses remain private
game data: this serialisation contract does not grant permission to publish them
before the existing reveal stage. Frozen Pydantic models reject unknown fields,
non-finite numbers and out-of-range scores.

## Hybrid scoring rules

All texts are validated before inference. Empty, whitespace-only, non-string,
overlength, malformed Unicode, non-whitespace control characters and text that
becomes empty after normalisation raise `GuessEvaluationInputError`. The existing
`PromptText` constraint is reused rather than defining a second character limit.
Its maximum Unicode size remains below the service's 8,000-byte embedding limit.

Normalisation uses Unicode NFKC and casefold, removes common straight/curly
apostrophes, treats other Unicode punctuation (including hyphens) as spaces, and
collapses whitespace. No stopwords are removed: `not`, `no` and `without` remain.
Accent differences are preserved except canonically equivalent Unicode forms.
Case-insensitive punctuation normalisation is a game rule, not proof of complete
semantic equivalence.

1. Equal normalised text receives **100**, category/method `exact_match`, with
   no AI service construction or inference. The same words in the same order also
   count as equal when they differ only in chat spelling (`ur` and `your`) or in
   small slips: at most one for every four words, each a single extra, missing or
   swapped letter inside a word of five or more letters. "sitting in ur private jet
   about to take off." therefore matches "Sitting in your private jet about to take
   off". A different word, such as `cat` and `car`, never matches this way.
2. Explicit `prompt_type="song"` selects deterministic textual song rules. Its
   original prompt must use `Title by Artist`; the **rightmost standalone `by`**
   separates title and artist. A guess without that separator is treated as a
   title, or an artist-only answer if it matches the original artist. Callers
   must resolve ambiguity themselves; do not select this mode from an arbitrary
   phrase containing `by` or from untrusted frontend input. Titles containing
   `by` are supported; artist names containing standalone `by` are ambiguous
   under this prototype convention.
3. Default/`semantic` mode embeds the **actual trimmed original text** and each
   remaining submitted guess through the same injected/shared `embed_text`.
   Normalised punctuation-stripped text is not substituted into AI requests.

Song scores are explicit game rules, independent of cosine thresholds:

| Textual outcome | Score | Category |
| --- | ---: | --- |
| Exact normalised full answer, or matching title and artist | 100 | exact_match |
| Exact title; artist omitted | 95 | very_close |
| Title and artist match allowing conservative spelling corrections | 90 | very_close |
| Spelling-corrected title; artist omitted | 85 | very_close |
| Exact title; explicitly different artist | 65 | related |
| Spelling-corrected title; explicitly different artist | 60 | related |
| Correct artist only, or different title by correct artist | 25 | weakly_related |
| Neither matches | 0 | unrelated |

Fuzzy comparison requires the same number of words (at least two), at least
eight characters in each full component, exactly one different word with at
least five characters on each side, and one insertion, deletion or adjacent
transposition in that word. Substitutions are rejected, as are fuzzy matches of
single-word/short titles. Thus `One Dnace` can match `One Dance`, while `Love`
versus `Live`, `One Day` versus `One Way`, and `Moon Light` versus `Moon Night`
cannot. These conservative rules intentionally miss some real typos and can
still confuse distinct longer titles. There is no external catalogue or audio
recognition, and no musical material is reconstructed.

Cosine is `dot(a,b)/(norm(a)*norm(b))`, using standard Python math. The helper
rejects empty, nonnumeric, boolean, non-finite, dimension-incompatible and
zero-magnitude vectors. Components are scaled before normalising to handle
extreme finite magnitudes; the final result is clamped to [-1, 1] against floating
point drift. Provider-vector failures become the existing `AIResponseError`.

Semantic game score is **`100 * max(0, raw_cosine)`**. Raw negative cosine is
retained. No rounding occurs before ranking; only the explanation formats the
cosine for readability. Round a score only in a future display component.

| Provisional raw-cosine range | Category |
| --- | --- |
| >= 0.70 | very_close |
| >= 0.45 and < 0.70 | related |
| >= 0.30 and < 0.45 | weakly_related |
| < 0.30 | unrelated |

Commit 2 adopts the requested 0.70/0.45/0.30 defaults; no new calibration evidence
was supplied or measured in this task. They remain configurable through
`ScoringThresholds`, and stored with the result. They have not been shown to
generalise across prompt types. Original Commit 1 reports retain `guess-v1` and
0.80/0.55/0.30 unchanged; the result model can still validate these historical
reports. `guess-v2` reports also stay valid. New evaluations use `guess-v3`, which
added the chat spelling rule above. A cosine of 1 remains `very_close` unless the
deterministic exact/song rule established an exact match. Change
`SCORING_VERSION` and its report literal when changing scoring semantics; retain
the actual threshold snapshot for reproducibility.

Results sort by unrounded score descending, preserving input order within genuine
ties. Joint competition ranks use exact calculated score equality, without a
random tie-break or a rounding tolerance. Empty eligible guesses return no
results or winner and make no requests; one guess receives rank 1. All-zero
scores can share rank 1 but do not establish a meaningful correct guess. Future
presentation must handle tied/no-positive-score outcomes explicitly.

## Azure reuse, cost and failure handling

The optional injected service needs only `embed_text(text, correlation_id=...)`.
If omitted, `get_ai_service()` is called lazily once it is needed and returns the
existing process-local shared client. Authentication, model deployment settings,
limits, retries and provider diagnostics stay in `ai_service.py` unchanged.

Calls are sequential. One operation caches embeddings by the actual trimmed
text, reusing the original and byte-identical duplicate guesses. It deliberately
does not merge differently punctuated/cased semantic inputs that might change
meaning. There is no process-wide or persistent embedding cache. A chain with
`U` distinct nonexact semantic guesses needs at most `1 + U` service calls;
exact-only, song-only and empty evaluations need zero. SDK/provider retry
attempts may increase wire requests; `embedding_requests` counts logical
`embed_text` calls, including failed calls, not internal attempts. Shared service
logs provide attempts, deployment, token usage and outcomes.

`guess_evaluation` logs correlation UUID, version, guess count, logical requests,
duration and safe AI outcome code, never prompt/guess text or arbitrary IDs.
No extra inference retry loop is added. Evaluation fails atomically: an AI failure
raises rather than returning partial results or fabricated zero scores. Earlier
successful embeddings may already have consumed quota; a retried job recomputes
them because there is no persistent cache.

| Failure | Future queue handling |
| --- | --- |
| `GuessEvaluationInputError` | Invalid input; terminal, inspect caller/snapshot without logging secret text |
| `AITimeoutError`, `AIRateLimitError`, `AIUnavailableError` | `retryable=True`; bounded queue retry/redelivery, respect `retry_after` and existing service retry budget |
| `AIConfigurationError`, `AIAuthenticationError` | Terminal until operator repairs settings, login or roles |
| `AIRequestError` | Terminal invalid request; fix inputs/configuration |
| `AIFilteredError`, `AIResponseError` | Terminal filtered/invalid provider response; record distinct outcome, do not assign zero |

No caller should make human guessing, voting or overall game completion depend
on AI availability. Queue retry, idempotence and poison-job policy belong to
Earl's future worker.

## Reproducible dataset and evaluation

`backend/evaluation/guess_pairs.json` contains 40 original hypothetical pairs,
covering creative themes, genres, emotions, hypothetical songs, paraphrases,
spelling, incomplete answers, unrelated guesses and difficult negation/wording.
The manually specified categories are prototype design expectations, including
assistant-authored examples, **not independently validated human ground truth**.
Five prompt groups (20 pairs) are development data; five different groups (20
pairs) are held out. Keep the split fixed and tune only on development groups.
No thresholds were fitted to the held-out set in this change.

From `backend/`, with the existing backend virtual environment:

```powershell
.venv/Scripts/python.exe -m pytest tests -q
.venv/Scripts/python.exe guess_evaluation_benchmark.py baseline --split all --output evaluation/baseline_results.json
```

Default pytest is credit-free. `baseline` never obtains a client and returns 100
only for normalised equality, otherwise 0/`unrelated`. It intentionally cannot
identify paraphrases. `smoke` and `dataset` require explicit `--live`; importing
the module does not make requests. The larger live dataset comparison was not
automatically run. Opt in separately:

```powershell
# Configure the existing AZURE_OPENAI_* settings and Azure CLI login first.
.venv/Scripts/python.exe guess_evaluation_benchmark.py smoke --live --local-settings local.settings.json --output evaluation/azure_smoke_results.json
.venv/Scripts/python.exe guess_evaluation_benchmark.py dataset --live --split development --local-settings local.settings.json --output evaluation/development_results.json
# After freezing any threshold choices, use a separate held-out run:
.venv/Scripts/python.exe guess_evaluation_benchmark.py dataset --live --split held_out --local-settings local.settings.json --output evaluation/held_out_results.json
```

`--local-settings` loads only `AZURE_OPENAI_*` values into that process, preserves
already-exported environment values and prints no settings. It does not modify
the ignored settings file. Standalone Python does not otherwise load Function
Core Tools settings. See [shared AI setup](ai-infrastructure.md) for CLI login,
deployment settings and quotas. Threshold overrides are `--very-close`,
`--related` and `--weakly-related` (strictly ordered in (0, 1]).

Smoke uses one prompt, an exact answer, a close paraphrase and an unrelated
answer. It checks the exact-only operation uses zero inference, the combined
operation makes three logical embedding requests, vectors have dimensions,
scores/ranks are valid, and JSON serialisation works. It records whether the
paraphrase ranks above the unrelated guess; an unexpected ordering produces a
nonzero exit with the actual report retained. The dataset runner continues
across failed chains, excludes each failed chain's pairs from classification
metrics, reports failures/exclusions explicitly and exits nonzero on failure.

Metrics have these definitions:

- **Classification accuracy:** correct five-category predictions divided by
  successfully evaluated pairs. Always inspect excluded pairs alongside it.
- **Macro-F1:** unweighted mean of F1 across the five fixed categories;
  `F1 = 2TP/(2TP+FP+FN)`. Undefined per-category values use zero, including absent
  categories. Precision/recall/support are also reported per category.
- **Exact-match performance:** precision and recall treating `exact_match` as
  the positive class against the dataset labels.
- **Paraphrase close recall:** fraction of `kind=paraphrase` cases classified
  exact or very close. Null if no such cases were successfully evaluated.
- **Ranking pairwise concordance:** within each prompt group, compare pairs
  with different expected relevance (exact=4, close=3, related=2, weak=1,
  unrelated=0). Correct score order earns 1, reversal 0, tied predicted scores
  0.5; average over comparable pairs. Equal expected labels are excluded.
- **Requests:** logical calls to the shared embedding method, including failed
  calls after service creation; internal retry attempts remain in shared logs.
- **Latency:** mean elapsed time per chain and total elapsed chain time divided
  by all attempted pairs (amortised pair latency). This includes local work,
  first-client/authentication overhead and retries, not just model inference.
- **Failure rate:** failed chain evaluations / attempted chains. Successful
  pairs and excluded pairs are separate counts; no failed scores are invented.

## Recorded Commit 1 verification (historical, preserved)

The credit-free 40-pair baseline report is retained in
`backend/evaluation/baseline_results.json` (26 December 2026 UTC):

| Metric | Exact baseline, all 40 pairs |
| --- | ---: |
| Classification accuracy | 0.4500 (18/40) |
| Macro-F1 | 0.295238 |
| Exact-match precision / recall | 1.0 / 1.0 (8 exact cases) |
| Paraphrase close recall | 0 / 8 |
| Ranking pairwise concordance | 0.703390 (59 comparable pairs) |
| Embedding calls | 0 |
| Mean chain latency | 0.235 ms |
| Amortised pair latency | 0.059 ms |
| Chain failure rate | 0 / 10 |

These timings describe one local baseline run, not a production latency claim.
The full hybrid dataset benchmark has not been run, so this change makes no
claim that AI improves classification accuracy or macro-F1 on these labels.

The backend suite passed **511 tests, with 3 skipped**, using
`.venv/Scripts/python.exe -m pytest tests -q` from `backend/` (21.83 seconds).
The three skipped tests are the existing opt-in `tests/test_ai_live.py` probes.
The new evaluator/benchmark modules account for 103 passing deterministic tests;
these use fake vectors and consume no Azure resources. The suite covers existing
endgame behaviour as well as the new scoring rules, vector validation, ranking,
caching, input validation, metrics and failure propagation.

The **real Azure smoke succeeded** at 2026-12-26 22:11:37 UTC using the shared
service, Azure CLI identity, documented resource endpoint and
`chaoscomposer-embeddings` deployment. Its retained report is
`backend/evaluation/azure_smoke_results.json`:

| Guess | Score | Raw cosine | Category | Rank |
| --- | ---: | ---: | --- | ---: |
| A mysterious underwater city | 100 | null | exact_match | 1 |
| An enigmatic submerged metropolis | 84.1346821801966 | 0.8413468218019661 | very_close | 2 |
| A birthday picnic in a meadow | 21.06821212599918 | 0.21068212125999183 | unrelated | 3 |

The vectors had **1,536 dimensions**, the exact-only check made **zero** calls,
and the combined chain made **three** logical embedding calls (original, close,
unrelated), with valid serialisable results. The measured chain duration was
9,207.13 ms, including initial shared-client/CLI authentication work: about
3,069.04 ms amortised per submitted guess for this one small evaluation. The
successful smoke had no service failures; this sample is too small to estimate
a production failure rate or latency distribution.

Two earlier attempts stopped before inference: first the local process/settings
had none of the required four Azure OpenAI settings; next the sandbox prevented
Azure CLI from writing its required `.azure/commands` log. The successful run
set only the documented endpoint, deployment names and `azure_cli` mode in the
child process, then used approved execution outside the sandbox. The ignored
`local.settings.json` was unchanged. Only the successful smoke response is
retained; earlier failures did not produce scored results. This verifies local
CLI access, not a newly deployed Function App's managed identity.

## Limitations and current integration boundary

This is a small prototype evaluation, not a validated commercial benchmark.
Creative interpretation and hand-assigned labels are subjective. Embeddings may
miss negation and reward similar wording with different meanings. Preserving
negation in normalisation prevents false *exact* matches, but does not solve
semantic negation. Genre/emotion distributions can differ substantially from
creative scenes; the thresholds remain provisional. Textual song rules are
conservative, language/convention-dependent and cannot determine whether two
similar titles really name the same work. There is no audio recognition.

The independent Commit 2 work supplies `evaluate_closed_chain`, validated
reveal-gated projections, cross-chain Master Guesser calculations, frontend
types/cards/statuses and automated tests. Earl's queue producer/worker,
job-status/persistence contract, claim/lease semantics and completion notification
are still missing. No gameplay handler runs inference, enqueues a job or writes
an AI result. Full hosted integration therefore remains blocked. The exact
remaining dependency and manual verification steps are recorded in
[ai-endgame-integration.md](ai-endgame-integration.md).

## Commit 1 files and suggested staging (historical)

Only new files are introduced:

- `backend/guess_evaluation.py`
- `backend/guess_evaluation_benchmark.py`
- `backend/tests/test_guess_evaluation.py`
- `backend/tests/test_guess_evaluation_benchmark.py`
- `backend/evaluation/guess_pairs.json`
- `backend/evaluation/baseline_results.json`
- `backend/evaluation/azure_smoke_results.json`
- `docs/ai-guess-evaluation.md`

From repository root, review then stage exactly these files:

```powershell
git add backend/guess_evaluation.py backend/guess_evaluation_benchmark.py backend/tests/test_guess_evaluation.py backend/tests/test_guess_evaluation_benchmark.py backend/evaluation/guess_pairs.json backend/evaluation/baseline_results.json backend/evaluation/azure_smoke_results.json docs/ai-guess-evaluation.md
```

Suggested commit message: `feat(ai): implement semantic guess evaluation and scoring`.
No commit, push, merge or deployment is performed by this implementation task.
