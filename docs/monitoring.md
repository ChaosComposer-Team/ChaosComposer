# Monitoring and diagnostics

ChaosComposer uses the Application Insights resource that already belongs to
the Function App, its Log Analytics workspace, and Azure Monitor platform
metrics. Monitoring adds an Azure Monitor Workbook and 12 alert rules, all free.
Four paid log alerts are kept as an optional template and are not deployed.

```text
Function App ── requests, traces, exceptions, host counters ──> Application Insights ─┐
ai_service.py ── ai_* log events ─────────────────────────────> (Log Analytics)       ├─> Workbook, KQL,
Cosmos DB, SignalR, Storage, Azure OpenAI ── platform metrics ──> Azure Monitor ──────┘   alert rules
```

| Path | Purpose |
| --- | --- |
| `infra/monitoring/queries/*.kql` | Diagnostic queries. They also run as they are in the portal's Logs page. |
| `infra/monitoring/optional-paid-log-alerts/*.kql` | Conditions of the paid alerts. Each returns a row only when its threshold is breached. |
| `infra/monitoring/shared/games.kql` | Which game used what, and the prices. The builder puts it into each `cost_*` query. |
| `infra/monitoring/build_workbook.py` | Layout. Generates `workbook.json` from the queries. |
| `infra/monitoring/workbook.bicep`, `free-alerts.bicep` | Deployed templates. They reference existing resources by name. |
| `infra/monitoring/optional-paid-log-alerts.bicep` | Paid log alerts. Not deployed. |
| `infra/monitoring/check_monitoring.py` | Read-only check of queries, alert logic, metric names and free alert allowance against Azure. |
| `infra/monitoring/telemetry_samples.txt` | Exact log lines shared by the unit tests and the live check. |
| `infra/monitoring/cosmos_log_samples.json` | The same for redacted Cosmos DB records. |
| `backend/log_redaction.py` | Removes room codes from Azure SDK logs. |

## Dashboard

Open the Azure portal, then Application Insights
`func-groupt-chaoscomposer-dev` > **Workbooks** > **ChaosComposer operations**.
Choose a time range at the top. Charts pick a suitable interval for it.

| Tab | Answers |
| --- | --- |
| Overview | Is the game healthy now? Error rate, p95 latency, timer, throttling and AI checks. |
| API | Which function is slow or failing? p50, p95 and p99 for each function. |
| Scaling | What happened to throughput, latency, errors, instances and dependencies during a load test? |
| Data and realtime | Cosmos DB request units and throttling, SignalR connections and messages, Storage, queue jobs. |
| AI | Requests, tokens, latency, retries, rate limits and fallbacks by feature. |
| Investigate | Failed requests, warnings, and the ordered trace of one operation. |
| Usage and cost | Function execution units and log ingestion. |
| Cost & Usage | Student credit, billed and estimated cost by service, completed games, and cost for each game. |

## Telemetry contract

The AI service writes `key=value` log messages. On 26 December 2026 the
deployed Python worker's records reached Application Insights with only host
fields in `customDimensions`, so the queries read the message with `parse-kv`.

| Event | Fields |
| --- | --- |
| `ai_request` | `operation deployment correlation_id feature attempts duration_ms outcome prompt_tokens completion_tokens total_tokens cached_tokens` |
| `ai_retry` | `operation deployment correlation_id feature attempt reason delay` |
| `ai_rate_limit` | `operation deployment correlation_id feature attempt retry_after` |
| `ai_initialization` | `outcome` |
| `ai_fallback` | `feature reason correlation_id` |
| `game_event` | `event=started`: `game players mode bars rounds`. `event=ended`: `game outcome duration_s` |

There is one `ai_request` for each service call. `attempts` includes retries,
and `duration_ms` includes the waits between them. `outcome` is `success` or an
`AIError` code.

Pass a label with each call, and record a fallback when players get curated
content instead:

```python
from ai_service import AIError, get_ai_service, record_ai_fallback

try:
    result = get_ai_service().generate_structured(
        prompt, Suggestions, correlation_id=context.invocation_id, feature="prompt_suggestions",
    )
except AIError as exc:
    record_ai_fallback("prompt_suggestions", exc, context.invocation_id)
    result = curated_suggestions()
```

- `feature` is optional. Calls without it appear as `unspecified`.
- Labels are 1 to 40 lowercase letters, digits or underscores, starting with a
  letter. The service rejects other values before it calls Azure.
  `record_ai_fallback` never raises and logs `invalid` instead.
- Always use a constant label. The format check blocks sentences but cannot
  recognise a single lowercase word typed by a player.
- New features appear in the workbook without changes to it. Active labels are
  `prompt_suggestions`, `secret_challenges`, `musical_evolution`, `prompt_matching`,
  `prompt_moderation`, `guess_reasoning`, `starter_composition` and `smoke_check`.
- Never log prompts, guidance, AI responses, tokens, keys or player details.

### Queue jobs

The queue worker logs one line when a job attempt ends:

```text
queue_job job_type=musical_evolution job_id=<uuid> outcome=succeeded attempt=1 queue_ms=1200 duration_ms=8500 game=1f0c9a4be27d
```

- `outcome` is `succeeded`, `failed`, `retry`, `duplicate`, `poison` or `dropped`
  (an unreadable message or a job that no longer exists).
- `attempt` is the message's dequeue count, and `queue_ms` is the time from
  enqueue to start.
- `job_id` is the Functions invocation ID. The stored job ID contains the room
  code, so it is not logged.
- `game` is the random ID of the game, or `none`.

Storage's `QueueMessageCount` metric is refreshed too slowly for live backlog and
had no data points when checked, so use the logged wait time.

## Reproduce

You need `az login` with access to the resource group, and the Bicep CLI
(`az bicep install`). Run from the repository root:

```bash
python infra/monitoring/build_workbook.py
python infra/monitoring/check_monitoring.py --timespan P7D
az deployment group what-if -g rg-groupt-chaoscomposer-dev -f infra/monitoring/workbook.bicep
az deployment group create -g rg-groupt-chaoscomposer-dev -f infra/monitoring/workbook.bicep
az deployment group what-if -g rg-groupt-chaoscomposer-dev -f infra/monitoring/free-alerts.bicep
az deployment group create -g rg-groupt-chaoscomposer-dev -f infra/monitoring/free-alerts.bicep
```

Repeating a deployment updates the same resources. For another environment,
pass the resource names as parameters. The subscription policy allows only
certain regions, so the workbook and paid alerts default to Germany West Central.
The free alert rules are global resources.

`backend/tests/test_monitoring.py` checks offline that the service emits the
sample lines, the queries use fields that exist, and `workbook.json` is current.

## Investigate an incident

1. Open **Overview** for the last hour and find the check that is not OK.
2. On **API**, find the affected function. Compare p50 with p95: if both rose,
   the function is slow for everyone. If only p95 rose, look for cold starts or
   one slow dependency.
3. On **Investigate**, copy an `OperationId` into the **Operation ID** box to see
   that request's log, Cosmos DB calls and AI calls in order.
4. Match the cause below.

| Sign | Likely cause | Action |
| --- | --- | --- |
| 503 with Cosmos DB 401 or 403 | Managed identity or data role | Check the role assignment in `docs/azure-setup.md`. |
| Cosmos DB 429 | Request unit limit reached | Check **Cosmos DB use by function** for the source. |
| Many 412 responses | Players updated one room together | Expected in small numbers. Look for retry loops. |
| `ai_rate_limit` | Azure OpenAI quota used up | Compare tokens with the quota in `docs/ai-infrastructure.md`. |
| `authentication` or `configuration` outcome | AI settings or role | Follow `docs/ai-infrastructure.md`. |
| Fallbacks rising, API healthy | AI is unavailable and the game is coping | No player outage. Check the reason. |
| Functions stopped alert | Host down, bad deployment or storage lock | Check recent deployments and host warnings. |
| SignalR quota near 100% | Free tier limit of 20 connections | Clients fall back to polling. Close old sessions. |

Three details affect how the data should be read:

- The Functions host records a returned 5xx response with `success == true`.
  The queries use the status code instead.
- The Python worker sends no `dependencies` records. The queries take Cosmos DB
  status, request units and duration from the Azure SDK's log lines.
- A Cosmos DB 400 with substatus 1004 is the SDK negotiating a query plan. It
  occurs on every timer run and is not a fault.

## Alerts

### Free rules, deployed

**No one is notified.** The rules have no action group, so a fired alert appears
only in the portal under **Monitor > Alerts**. Someone has to look there.

Metric rules run every 5 minutes over the last 15 minutes:

| Rule (`chaoscomposer-...`) | Fires when | Series |
| --- | --- | --- |
| `api-unhandled-errors` | At least 5 HTTP 500 responses | 1 |
| `api-dependency-errors` | At least 5 HTTP 503 responses, usually unavailable game storage | 1 |
| `api-latency` | Average above 1 s over at least 20 responses with status 200 | 2 |
| `functions-stopped` | Fewer than 30 executions of any function. The game timer alone should run 60 times. | 1 |
| `cosmos-throttling` | More than 10 Cosmos DB responses with status 429 | 1 |
| `openai-rate-limited` | At least 3 Azure OpenAI responses with status 429 | 1 |
| `signalr-connections` | At least 80% of the connection quota, 16 of 20 | 1 |
| **Total** | | **8 of 10 free** |

Activity Log rules react to events and use no time series:

| Rule (`chaoscomposer-...`) | Fires when |
| --- | --- |
| `function-app-changed` | The Function App is stopped or its configuration is written. Planned setting changes also fire it. |
| `resource-deleted` | A main project resource or a role assignment is deleted. |
| `deployment-failed` | A deployment to the resource group fails. |
| `service-health` | Azure reports an incident, maintenance or required action in Germany West Central, Sweden Central or globally. It covers every service there, not only ours. |
| `resource-health` | Azure reports a project resource as unavailable or degraded, and a user did not cause it. |

Limits:

- Firing has not been tested live. That would need a real fault or generated load.
- The metric rules see less than the paid log rules. Latency is an average, not
  p95, and it includes AI requests. Errors use a count, not a percentage, and
  502 and 504 responses are not covered. AI failures other than rate limits
  have no free rule.
- A failing game timer is hidden if players generate 30 or more executions in the
  window. If the platform stops sending the metric completely, the rule may not
  fire, because missing data is not zero.
- `Microsoft.ResourceHealth` is not registered in the subscription, and no Resource
  Health event appeared in its Activity Log. That rule may stay silent until an
  owner registers the provider.

### Why they are free

Checked on 26 December 2026:

- The [Azure Monitor pricing page](https://azure.microsoft.com/pricing/details/monitor/)
  includes 10 monitored metric time series per month. It states that Activity Log,
  Service Health and Resource Health rules have no charge.
- [Each combination of resource, condition and dimension value is one time series](https://learn.microsoft.com/azure/azure-monitor/alerts/alerts-metric-multiple-time-series-single-rule).
  Every condition here has one resource and at most one fixed dimension value, so
  the total cannot grow. Dynamic thresholds have no free allowance and are not used.
- The subscription had no metric rules before, so 2 series remain. The pricing page
  does not say whether the 10 are shared across a billing account. The billing
  account we can see contains only this subscription. Usage in any account we
  cannot see is unknown. Each series beyond 10 costs $0.10 a month.

Run `check_monitoring.py` before adding a metric rule. It counts the time series in
the whole subscription and fails above 10.

### Notifications

To notify someone, create an action group with their consent and pass its ID:

```bash
az deployment group create -g rg-groupt-chaoscomposer-dev -f infra/monitoring/free-alerts.bicep \
  -p actionGroupIds='["<action group resource ID>"]'
```

Alerts and notifications are billed separately. Free amounts each month:

| Type | Free | After that |
| --- | --- | --- |
| Email | 1,000 | $0.02 per 1,000 |
| Azure mobile app push | 1,000 | $0.02 per 1,000 |
| Webhook | 100,000 | Billed |
| Secure webhook | Unclear: the pricing page says 1, the price list 1,000 | Billed |
| SMS | None for UK numbers | $0.036 each |
| Voice call | 10 | $0.02 each to UK numbers |

Email or app push is the free choice for this project. Avoid SMS.

### Optional paid log alerts, not deployed

These are more precise than the free rules but cost about $0.50 each a month, $2.00
in total. Tharun has decided not to activate them.

| Rule (`chaoscomposer-log-...`) | Fires when, over 15 minutes |
| --- | --- |
| `api-server-errors` | At least 5 responses and 5% of responses are 5xx |
| `api-latency` | p95 above 2 s over at least 20 requests, excluding AI requests |
| `game-timer-stopped` | Fewer than 30 successful timer runs |
| `ai-failures` | At least 3 and 20% of AI requests fail, excluding content filtering and probes |

The template refuses to deploy unless the cost is accepted explicitly:

```bash
az deployment group what-if -g rg-groupt-chaoscomposer-dev \
  -f infra/monitoring/optional-paid-log-alerts.bicep -p acceptMonthlyCharges=true
```

All thresholds come from a small amount of coursework traffic. Review them after
the load tests.

## Cost and sampling

Prices are from the [Azure Retail Prices API](https://learn.microsoft.com/rest/api/cost-management/retail-prices/azure-retail-prices)
on 26 December 2026, in US dollars before tax.

| Item | Monthly cost |
| --- | --- |
| Workbook and platform metrics | No charge |
| 5 Activity Log, Service Health and Resource Health alerts | No charge |
| 7 metric alerts, 8 time series | $0 within the first 10 series, then $0.10 each |
| Optional: 4 log alerts, every 15 minutes | Not deployed. 4 x $0.50 = $2.00 |
| Log ingestion | First 5 GB free per billing account, then $2.99 per GB |

- An idle day ingests about 105 MB, or 3.2 GB in a 30-day month. Most of it
  comes from Cosmos DB SDK logs written by the 15-second game timer. This uses
  about 63% of the free allowance before anyone plays.
- The same timer accounts for about 96% of the request units logged so far. A
  longer interval would reduce both costs but delay expired rounds.
- `backend/host.json` keeps every request and samples other telemetry when an
  instance sends a lot of it. Request counts and percentiles stay exact. Counts
  from logs use `sum(itemCount)` and become estimates under load. No sampling
  had occurred in the stored data when checked.
- No diagnostic settings are enabled. They would add per-operation resource logs
  and use the same ingestion allowance.

Actual spending is on the **Cost & Usage** tab and in Cost Management.

## Cost & Usage

The tab answers two questions: how much of the student credit is left, and what does a
game cost? It uses no new resource, no alert and no billing right for the game.

| Panel | Source | Kind |
| --- | --- | --- |
| Credit: total, used, left, expiry | Consumption `credits/balanceSummary` and `lots` of the billing profile | Reported by Microsoft |
| Whole subscription by resource group, ChaosComposer by service | Cost Management `query` | Billed, a day or more late |
| Service estimates, games, averages, daily chart | Application Insights | Estimated |
| Billed and estimated | Both, joined on the page | |

- **Credit works for this Azure for Students subscription.** The older
  `Microsoft.Consumption/balances` API does not. The tab takes the billing profile from
  the subscription itself, so nobody sees the credit of another subscription by mistake.
- **Status:** Low at 25% or 60 days left, Critical at 10% or 14 days.
- **Access:** Azure answers with the rights of the person who opens the workbook. Players
  and hosts have none. A teammate without billing access sees "Not available". The Function
  App's identity has no billing role.
- **Few requests:** billing data is loaded only when the tab is opened. Cost Management
  answered with 429 after a few queries in a row, so the tab sends only two. If a panel is
  empty, wait a minute and refresh.

### Cost of a game

A game gets a random ID at its start (`backend/game_usage.py`), and one log line at the
start and one at the end. Everything else was already in the logs:

1. A request belongs to the room in its URL, from the room's first request until the next
   game starts there. A queue job belongs to the game in its `queue_job` line.
2. `operation_Id` connects a request with its AI tokens and Cosmos DB request units. Each
   operation has at most one game, so nothing is counted twice.
3. Use is multiplied by list prices, in US dollars before tax
   ([Azure Retail Prices API](https://learn.microsoft.com/rest/api/cost-management/retail-prices/azure-retail-prices), 29 December 2026):

| Service | Price | Free each month |
| --- | --- | --- |
| `gpt-4.1-mini`, Global Standard, 1M tokens | $0.40 input, $0.10 cached, $1.60 output | |
| `text-embedding-3-small`, Global Standard, 1M tokens | $0.02 | |
| Functions Flex Consumption, on demand | $0.000037 per GB-second, $0.40 per 1M runs | 100,000 GB-s, 250,000 runs |
| Cosmos DB serverless | $0.305 per 1M request units | |
| SignalR Free | $0 | |
| Log ingestion | $2.99 per GB | 5 GB |

```text
AI        = (input - cached) x 0.40 + cached x 0.10 + output x 1.60, per 1M tokens
Functions = max(1 s, duration) x 2 GB x 0.000037 + 0.0000004, per run
Data      = request units x 0.305, per 1M
```

Game costs ignore free amounts, because those depend on everything else in the month.
"Estimated bill" subtracts them. The game timer, health checks and rooms without a game are
shown as "Not part of a game". Storage and stored data are only in the billed numbers.

| Status | Meaning |
| --- | --- |
| Completed | The last vote or its deadline passed. |
| Cancelled, Abandoned | Ended by the host, or too few players were left. |
| In progress, Expired | No ending yet, with or without activity in the last two hours. |
| Unknown | An older game without proof of its ending. |

### Measured, 29 November to 29 December 2026

| Service | Billed | Estimated bill | Why they differ |
| --- | --- | --- | --- |
| Functions | $1.72 | $2.94 | Runs share instances, which the estimate ignores, and the bill is late |
| Azure OpenAI | $0.29 | $0.19 | Local tests and benchmarks are billed but are not in the game's telemetry |
| Cosmos DB | $0.12 | $0.11 | Stored data |
| Storage | $0.10 | | Not estimated |
| **ChaosComposer** | **$2.23** | | 2.2% of the $100 credit, which has $97.77 left |

- **The idle game costs more than playing it.** The timer that runs every 15 seconds used
  about 70% of the estimated Functions time and more than the monthly free amount by itself.
- **AI is about 9% of a game's estimated cost.** Nine completed games averaged $0.073, of
  which $0.010 was AI. Most of the rest is short requests: 89% of the requests to a room
  only read its state, and each is billed as a full second.
- So a longer timer interval and fewer status requests would save more than fewer AI calls.
  Neither has been tried.

Nine games, many of them short tests, say nothing about cost at scale.

### History and limits

- Logs are kept for 90 days. 45 earlier games could be recovered from request records: start,
  use, often the mode, and an ending for 14 of them. Their players, bars and rounds were never
  logged, so those cells stay empty. The first AI logs are from 26 December.
- Tests against the deployed game look like games. Local tests do not appear.
- Under heavy load, Application Insights keeps a sample of the logs. Queries scale it up with
  `itemCount`, but a game's own start or end line could then be missing.
- Failed AI attempts have no token count. Logs arrive a few minutes late.
- A game that started before the chosen period is counted as "Not part of a game".
- Prices are constants in `shared/games.kql`. Check them if a tier or region changes.

## Room codes in logs

The room code is the Cosmos DB partition key, and the Azure SDK logs that header
with every request. `backend/log_redaction.py` replaces the value with `REDACTED`
before the record leaves the Python worker. Status, request units, duration,
activity ID, method and URL are unchanged, so per-function cost and performance
data still work. `pattern_store.py` installs the filter when it creates the client.

| Location | State |
| --- | --- |
| Partition key header in Azure SDK log records | Redacted by the Python logging filter in `pattern_store.py`. |
| `requests.url`, `HttpPath` and `url.path` for `/api/sessions/<code>` routes | **Not redacted.** The Functions host writes these outside Python. |
| Records already stored | Unchanged until their retention period ends. |

So room codes will still be in Application Insights after deployment, and anyone
with log access can read them. Removing them from request records would need a
different route design or an ingestion-time transformation. No other location was
found in a 30-day search of logs, exceptions, custom metrics and request fields.
The SDK records contain no player tokens, prompts or request bodies.

If the Azure SDK's Cosmos DB diagnostics logging is ever enabled, test this again,
because it logs in a different way.

## Load tests

For runs documented in [scaling-results.md](scaling-results.md):

1. Note the UTC start and end time of each `load_test.py` run.
2. Set the workbook's time range to that window and open **Scaling**.
3. Export the timeline table to Excel and compare it with the script's JSON.

Client latency includes the network, so it will be higher than server latency.
`Instances` counts instances that served a request, while the platform
`InstanceCount` metric also includes idle ones. The Function App currently
allows up to 100 instances with 2,048 MB each. The platform `CpuPercentage`
metric reports 0 on this plan, so the CPU chart uses the host's own counter,
which does not include the Python worker process.

The load test creates rooms and uses request units and log allowance. The Free
SignalR tier stops at 20 connections and 20,000 messages a day.

## Demonstration

1. **Overview:** show the health checks and explain why p95 matters more than the
   average.
2. **API:** show a cold start as the gap between p50 and p99.
3. **AI:** generate prompts in the game, then show tokens, latency and the share of
   the request spent waiting for AI. Logs take a few minutes to arrive.
4. **Investigate:** paste that request's `OperationId` and follow it from HTTP
   request to Cosmos DB and Azure OpenAI.
5. **Scaling:** show a recorded load-test window.
6. **Cost & Usage:** show the credit, compare the billed and estimated cost, then pick a game
   and explain its AI and other cost.
7. **Repository:** show that the workbook and alerts are deployed from code.

Cloud skills shown: metrics, logs and trace correlation; service-level thresholds;
infrastructure as code with preview before deployment; finding scaling
bottlenecks; cost attribution to a single game; cost control through sampling, free allowances and alert frequency;
managed identity access; and keeping private data out of telemetry.

## Verification status, 26 December 2026

| Area | Status |
| --- | --- |
| API, Functions, instances | Measured: 2,116 HTTP requests over 30 days, p95 253 ms, 9 server errors. Eight were AI probes sent before the AI settings were restored. |
| Cosmos DB, SignalR, Storage | Measured. No throttling recorded. |
| Azure OpenAI | Measured from operator and developer probes only. No player traffic yet. |
| AI retries, rate limits, fallbacks | Empty in Azure. Parsing was checked with synthetic lines in the real query engine. |
| `feature` label | Implemented in the shared AI service (existing historical records before deployment show `unspecified`). |
| Room code redaction | Implemented and tested with the real SDK logging policy, and its output with the real query engine. |
| Queue jobs | Measured since 28 December 2026. |
| Cost & Usage | Deployed on 29 December 2026, with every earlier tab kept. Every query and billing request in it was answered correctly by Azure. Costs, statuses and double counting were checked with made-up games in the real query engine. Its appearance in the portal, and the panel that joins two others, have not been checked. |
| Game ID, `game_event`, cached tokens | Deployed. Two live three-player games on 29 December 2026 had complete rows: $0.044 with prompt matching (27 AI requests) and $0.032 without (20). Both were played by a script in under a minute, so real games cost more. |
| Cosmos DB normalised RU and throttled percentage, Azure OpenAI time to response | Defined by Azure but returned no data points here, so they are not used. |
| Function App and plan CPU | Unavailable: reported 0 or no data. |
| Workbook | Deployed. Every query and metric in it ran without errors. Its appearance in the portal has not been checked. |
| Free alerts | Deployed: 12 rules, 8 time series, no recipients. Firing has not been tested. |
| Paid log alerts | Validated only. Not deployed. Each condition was tested on both sides of its threshold with synthetic rows. |
