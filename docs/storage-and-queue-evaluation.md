# Database and background processing evaluation (Phase 3 — E4)

This document records live Cosmos DB Request Unit (RU) and latency measurements,
partitioning and query analysis, throttling behaviour, and queue concurrency
sizing against the project's shared Azure OpenAI quotas.

Raw benchmark output is stored in `backend/evaluation/e4_cosmos_benchmark.json`
(captured 27 December 2026 UTC) using `backend/scripts/benchmark_cosmos_queue.py`.

## 1. Environment and configuration

| Component | Resource / setting | Notes |
| --- | --- | --- |
| Cosmos DB account | `cosmos-groupt-chaoscomposer-dev` (Germany West Central) | Capacity mode: **Serverless** (`EnableServerless`), public network access enabled |
| Database / container | `chaoscomposer` / `gameState` | Single shared container partitioned by `/roomId` |
| Function App | `func-groupt-chaoscomposer-dev` (Germany West Central) | Linux Flex Consumption, 2048 MB instance memory |
| Queue Storage | `rggrouptchaoscomposa3b8` → `ai-evaluation-jobs` (+ `-poison`) | Identity-based connection (`AzureWebJobsStorage__queueServiceUri`) |
| Azure OpenAI | `aoai-chaoscomposer-dev` (Sweden Central) | Global Standard deployments shared across all features |

## 2. Live Cosmos DB RU and latency benchmark

The benchmark seeded one isolated synthetic partition (`BENCH-E4-*`) containing
one room document, four chains (four v2-shaped versions each), and four
`completed` `ai_job` documents (so the live 15-second outbox timer ignored them),
ran each operation from a UK developer client via `AzureCliCredential`, and
deleted all synthetic documents in a `finally` block.

| Operation | n | Mean (ms) | p95 (ms) | Mean RU | Max RU | Notes |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `create_room` | 1 | 456.39 | 456.39 | 10.86 | 10.86 | First call; includes TLS, Entra token, and routing-table warm-up |
| `create_chain_4_versions` | 4 | 57.48 | 80.82 | 17.00 | 17.00 | Larger document (4 rounds × 4 tracks) |
| `create_ai_job` | 4 | 50.10 | 50.85 | 12.00 | 12.00 | Deterministic ID (`aijob:{match_id}:{chain_id}:{job_type}`) |
| `point_read_room` | 10 | 53.17 | 105.67 | 1.00 | 1.00 | Minimum RU cost via `(id, roomId)` |
| `point_read_ai_job` | 10 | 46.72 | 48.79 | 1.00 | 1.00 | Minimum RU cost via `(id, roomId)` |
| `query_partition_chains_full` | 10 | 49.25 | 63.11 | 3.15 | 3.15 | Single-partition `SELECT *` for 4 chains |
| `query_partition_jobs_full` | 10 | 46.78 | 48.35 | 3.03 | 3.03 | Single-partition `SELECT *` for 4 jobs |
| `query_partition_jobs_projected` | 10 | 47.01 | 48.24 | 3.03 | 3.03 | Projected 4 fields (matches full on small payloads) |
| `query_cross_partition_outbox` | 10 | 100.81 | 104.12 | 0.00* | 0.00* | Empty result set; see measurement caveats below |
| `replace_ai_job_etag` | 10 | 49.50 | 51.66 | 10.67 | 10.67 | Conditional write (`IfNotModified`) |
| `replace_ai_job_etag_412` | 3 | 25.85 | 26.64 | 10.67* | 10.67* | Stale ETag rejected before commit; see caveat below |
| `create_ai_job_dedup_409` | 3 | 27.16 | 27.95 | 10.67* | 10.67* | Duplicate ID rejected before commit; see caveat below |

### Measurement caveats

* **Cross-partition outbox RU (`0.00*`):** The outbox query matched zero pending
  unqueued documents, so `azure-cosmos` `by_page()` yielded no pages and the
  script's loop did not record the empty-response `x-ms-request-charge` header.
  The query is **not** zero-cost in Cosmos DB; its latency (100.81 ms mean,
  104.12 ms p95) accurately reflects the cross-partition fan-out and sort.
* **409 / 412 conflict RUs (`10.67*`):** The Python `azure-cosmos` SDK does not
  update `client_connection.last_response_headers` when an exception is raised.
  Both conflict rows therefore retained the `10.67` RU header from the preceding
  `replace_ai_job_etag` call. Actual conflict charges are lower and are carried
  on `exc.headers`. Their recorded latencies (~26–27 ms, roughly half a
  successful write) are accurate and confirm fast precondition rejection.
* **Client location:** Latencies were measured from the UK to Germany West
  Central (internet round trip). In-region calls from `func-groupt-chaoscomposer-dev`
  to `cosmos-groupt-chaoscomposer-dev` (both in Germany West Central) avoid that
  WAN hop and will have lower baseline latency.

## 3. Partitioning and query analysis

### Why `/roomId` partitioning works well here

* **Co-located room lifecycle:** Rooms, musical chains, and internal `ai_job`
  documents all share `roomId` as their partition key. Hot-path reads (`get_room`,
  `get_chain`, `get_job`) execute as **1.00 RU point reads** (~3× cheaper than a
  3.03–3.15 RU single-partition query), and expired-room cleanup deletes an
  entire room's chains and `ai_job` documents inside a single partition.
* **Bounded partition size:** Each room holds 1 room document, up to 6 chains
  (capped at 12 contributions per chain), and a small number of `ai_job`
  documents. Even across multiple "Play Again" matches, partitions remain tiny
  compared to Cosmos DB's per-partition limit, and distinct rooms spread
  naturally across logical partitions with no hot-partition risk.
* **Estimated per-job Cosmos cost:** One `ai_job` lifecycle executes:
  `create_ai_job` (12.00 RU) + `_dispatch` replace (~10.67 RU) + worker
  `get_job` (1.00 RU) + claim replace (~10.67 RU) + complete replace (~10.67 RU)
  ≈ **45.01 RU** for the job document itself (plus room document updates for
  `ChainAIRecord`, guarded by monotonic status ranking so stale writes exit early).
* **Projected vs. full queries:** On the small synthetic jobs (empty `results`),
  `SELECT *` and the 4-field projection both cost **3.03 RU** because query and
  index overhead dominate. Projecting fields still becomes worthwhile once full
  evaluation payloads grow, while point reads remain preferred whenever `job_id`
  is known.

### Primary query cost to watch: cross-partition outbox sweep

`CosmosAIJobRepository.list_unqueued_jobs` runs every **15 seconds** inside
`process_expired_games` (240/hour, **5,760 sweeps/day**) with
`enable_cross_partition_query=True` and `ORDER BY c.created_at ASC`. Even on a
small container, its mean latency (**100.81 ms**) is **2.16×** a single-partition
query (46.78 ms).

**Recommended optimisations (if traffic scales):**
1. Add a composite index on `(type ASC, status ASC, created_at ASC)` or remove
   `ORDER BY c.created_at ASC` (strict FIFO ordering is unnecessary for rare
   outbox recovery).
2. Reduce the outbox sweep cadence (e.g., every 60 seconds instead of 15) since
   normal jobs are dispatched immediately and the sweep only handles failed
   queue pushes.
3. On Serverless, if the container stays idle for long stretches, pause or disable
   the sweep when `AI_EVALUATION_QUEUE_ENABLED=0` so background timer polls do
   not accrue idle RU charges.

## 4. Throttling and fault tolerance

* **Serverless mode:** `EnableServerless` bills strictly per RU consumed with no
  idle provisioned-throughput cost, which fits a coursework workload with bursty
  play sessions. Under sustained high concurrency, Cosmos DB may still return
  HTTP `429 Too Many Requests`.
* **Application handling:** `azure-cosmos` automatically honours `429` retry
  headers on eligible requests (with `retry_write=0` on conditional ETag
  replaces/deletes to prevent ambiguous writes). If retries exhaust,
  `pattern_store.cosmos_operation()` maps HTTP `408`, `429`, and `5xx` to
  `CosmosUnavailableError` (a `CosmosStoreError` subclass).
  * **HTTP endpoints** return `503 storage_unavailable` so clients can retry
    idempotent submissions safely.
  * **Queue workers** catch `CosmosStoreError` as retryable, reset the job doc to
    `pending` (best effort), and re-raise so Azure Queue Storage redelivers the
    message rather than dropping it.
* **Observability:** Existing resource-group alert rules monitor Cosmos
  throttling (`chaoscomposer-cosmos-throttling`) and OpenAI rate limiting
  (`chaoscomposer-openai-rate-limited`).

## 5. Queue concurrency and AI quota bottleneck analysis

### Queue trigger configuration (`backend/host.json`)

```json
"queues": {
  "maxPollingInterval": "00:00:05",
  "visibilityTimeout": "00:00:15",
  "batchSize": 4,
  "maxDequeueCount": 5,
  "newBatchThreshold": 2,
  "messageEncoding": "base64"
}
```

### Shared Azure OpenAI quotas (`docs/ai-infrastructure.md`)

| Deployment | Model | Request limit | Token limit |
| --- | --- | --- | --- |
| `chaoscomposer-embeddings` | `text-embedding-3-small` (v1) | 100 / 10 seconds | 100,000 / minute |
| `chaoscomposer-gpt` | `gpt-4.1-mini` (`2025-04-14`) | 100 / 60 seconds | 100,000 / minute |

### Bottleneck and sizing

* **AI inference is the dominant bottleneck, not Cosmos DB:** In the recorded
  live smoke test (`docs/ai-guess-evaluation.md`), a single chain's 3 embedding
  calls took **9,207 ms** (including initial shared-client/CLI auth warm-up),
  and `aoai-chaoscomposer-dev` sits in Sweden Central (cross-region from Germany
  West Central). Decoupling evaluation onto Azure Queue Storage prevents this
  multi-second latency from blocking gameplay HTTP requests or SignalR updates.
* **Per-instance concurrency vs. embedding quota:** `evaluate_chain_guesses`
  issues at most `1 + U` sequential embedding calls per chain (excluding exact
  matches). In a maximum 6-player room, the prompt owner and round-1 assignee
  cannot guess, leaving at most 4 eligible guessers (**≤ 5 embedding calls/chain**).
  With `batchSize: 4`, one Functions instance processes at most **20** logical
  embedding calls concurrently — comfortably under the **100 req / 10 s**
  embedding quota.
* **Horizontal scale-out risk:** `batchSize` is applied **per worker instance**.
  Under Flex Consumption scale-out, ~5 busy instances hitting the same 10-second
  window could approach the shared 100 req / 10 s embedding cap (and any future
  chat-based jobs share `chaoscomposer-gpt`'s tighter 100 req / 60 s quota with
  live prompt suggestions, moderation, and starter compositions).
* **Combined retry budget:** `ai_service.py` defaults to `AZURE_OPENAI_MAX_RETRIES=1`
  (2 attempts per logical call). Combined with `maxDequeueCount: 5`, a
  persistently failing transient job makes up to **10 total attempts** before
  moving to `ai-evaluation-jobs-poison` (with at least `4 × 15s = 60s` of
  visibility-timeout backoff across retries). If rate limits occur during heavy
  load testing, lowering `maxDequeueCount` to `3` or `batchSize` to `2` reduces
  retry amplification against the shared quota.
* **Graceful degradation:** Poisoned jobs are handled by
  `process_ai_evaluation_poison_job`, transitioning the chain's `ChainAIRecord`
  to `unavailable` (`evaluation=None`) so players never remain stuck on `pending`
  and human guessing/voting continues unaffected.

## 6. How to reproduce

From `ChaosComposer/` with `backend\.venv` active and an `az login` identity
holding `Cosmos DB Built-in Data Contributor` on `cosmos-groupt-chaoscomposer-dev`:

```powershell
$env:COSMOS_AUTH_MODE = "azure_cli"
$env:COSMOS_ENDPOINT = "https://cosmos-groupt-chaoscomposer-dev.documents.azure.com"
$env:COSMOS_DATABASE_NAME = "chaoscomposer"
$env:COSMOS_CHAINS_CONTAINER = "gameState"
python backend/scripts/benchmark_cosmos_queue.py --iterations 10
```