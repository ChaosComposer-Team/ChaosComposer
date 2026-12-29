# Shared AI service

HTTP-triggered and queue-triggered Functions can call the same synchronous Python
service from their handlers. Access the service inside the handler so Azure
OpenAI configuration and credentials are only needed when a feature uses AI.
Each Functions worker process lazily creates and reuses its SDK client and
Entra token provider. Settings are read on first successful use. Restart the
worker after changing them.

```python
from pydantic import BaseModel, ConfigDict

from ai_service import get_ai_service


class Challenge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruction: str


ai = get_ai_service()
idea = ai.generate_text(
    "Suggest a short rhythm exercise.",
    system="Return one sentence.",
    max_output_tokens=80,
)
challenge = ai.generate_structured(
    "Suggest a secret rhythm challenge.",
    Challenge,
    max_output_tokens=120,
)
vector = ai.embed_text("A short three-beat pattern")
```

| Caller | Interface |
| --- | --- |
| Tharun | Use `generate_text` for prompts and `generate_structured` with feature-owned schemas for challenges or musical evaluation. |
| Adrian | Pass the feature's composition schema to `generate_structured` and validate the returned Pydantic model against the editor's musical constraints. |
| Ayushi | Use `embed_text` for semantic comparisons and `generate_structured` when guessing needs a machine-readable response. Handle the service's content-filter error in the moderation integration. |
| Paul | Pass game-host instructions through `system` and use a feature-owned challenge schema with `generate_structured`. |
| Earl | Call the methods directly from the queue-triggered Function and pass the invocation UUID as `correlation_id`. |

Use feature-owned schemas and prompts in HTTP or queue handlers. Pass the
Functions invocation UUID to group all AI operations from one invocation:

```python
ai = get_ai_service()
# Tharun
match = ai.generate_structured(
    evaluation_prompt, PromptMatch, max_output_tokens=300,
    correlation_id=context.invocation_id,
)
# Adrian
composition = ai.generate_structured(
    composition_prompt, EditableComposition, max_output_tokens=450,
    correlation_id=context.invocation_id,
).model_dump(mode="json")
# Ayushi
guess_vector = ai.embed_text(guess, correlation_id=context.invocation_id)
# Paul
challenge = ai.generate_structured(
    challenge_context, Challenge, system=host_instructions, max_output_tokens=150,
    correlation_id=context.invocation_id,
)
```

Use object schemas supported by Azure's strict JSON Schema subset. Keep fields
required, use nullable types for fields that can hold null, and close nested
objects to additional properties. Use Pydantic validators for domain
constraints that Azure's schema subset cannot express. See the
[structured output schema rules](https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/structured-outputs#supported-schemas-and-limitations).

## Prompt ideas and secret challenges

Prompt suggestions and AI-hosted secret challenges are implemented in
`backend/ai_prompts.py`. See [ai-prompts.md](ai-prompts.md) for the interface,
fallback, privacy rules and moderation boundary.

## Musical evolution commentary

The queue worker writes commentary about each finished chain. See
[Musical evolution reveal](musical-evolution.md) for the request, checks,
fallback and evaluation. Its handler is registered with
`register_ai_job_handler`, which also accepts an `on_failure` hook that runs when
a job has failed for good.

[AI prompt matching](prompt-matching.md) uses the same worker to estimate how well
each final loop fits its prompt.

`generate_structured` accepts `timeout=` (1 to 60 seconds for each attempt) for
background jobs with longer output. Keep the default for requests that a player
waits for.

## Azure OpenAI setup

The service uses Azure OpenAI v1 Chat Completions and Embeddings. The project
resource is `aoai-chaoscomposer-dev` in Sweden Central, in
`rg-groupt-chaoscomposer-dev`. Azure reports these Global Standard limits:

| Deployment | Model and version | Request limit | Token limit |
| --- | --- | --- | --- |
| `chaoscomposer-gpt` | `gpt-4.1-mini` (`2025-04-14`) | 100 per 60 seconds | 100,000 per minute |
| `chaoscomposer-embeddings` | `text-embedding-3-small` (version `1`) | 100 per 10 seconds | 100,000 per minute |

Both deployments have capacity 100. Azure reports the per-deployment request
and token limits above. All features and workers share each deployment's
quota. The embedding request limit renews every 10 seconds.

Use Azure deployment names in the settings. Run live tests when selecting or
changing deployments. The chat deployment must accept system messages,
`max_completion_tokens`, and strict JSON Schema response formats. The service
sends `temperature` only when requested by a caller. Use it with deployments
that support it. Compare embeddings generated with the same deployment and
model version.
[Structured outputs](https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/structured-outputs),
[Chat Completions parameters](https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/chatgpt),
[Embeddings](https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/embeddings).

| Setting | Value |
| --- | --- |
| `AZURE_OPENAI_ENDPOINT` | `https://aoai-chaoscomposer-dev.openai.azure.com/` |
| `AZURE_OPENAI_CHAT_DEPLOYMENT` | `chaoscomposer-gpt` |
| `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` | `chaoscomposer-embeddings` |
| `AZURE_OPENAI_AUTH_MODE` | `azure_cli` locally and `managed_identity` in Azure. |
| `AZURE_OPENAI_MANAGED_IDENTITY_CLIENT_ID` | Client ID of the Function App's user-assigned runtime identity. Leave empty when using an enabled system-assigned identity. |
| `AZURE_OPENAI_TIMEOUT_SECONDS` | Optional network timeout per I/O phase, default 15 seconds, range 1–60. |
| `AZURE_OPENAI_MAX_RETRIES` | Optional. Defaults to 1 retry, range 0–2. |
| `AZURE_OPENAI_MAX_OUTPUT_TOKENS` | Optional per-request ceiling, default 2048, range 1–8192. The default request limit is the smaller of 512 and this ceiling. |

Grant each developer who needs live access the **Cognitive Services OpenAI User**
role on the resource and sign in with `az login`. In Azure, grant the same role
to the Function App's runtime identity. Configure Azure settings on the backend
Function App and local settings in the backend's ignored `local.settings.json`.
For the existing user-assigned identity, use the client ID of
`func-groupt-chaoscomposer-dev-uami`. The role assignment uses the identity's
principal ID. The client uses Azure CLI locally and requires the Function App's
managed identity endpoint in Azure. Keep these settings on the backend.
[Microsoft Entra authentication and role assignment](https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/managed-identity).

Chat prompts and system instructions together have a 24,000 UTF-8 byte limit.
Each embedding request takes one nonempty input of up to 8,000 UTF-8 bytes.
The limits apply before network access.

## Failures, logging and queue processing

Catch `AIError` at the feature boundary and use its type, `code` and
`retryable` flag to decide what to do. Return your feature's safe response to
players. The service maps provider errors and excludes provider payloads from
its exceptions.

| Exception | Meaning |
| --- | --- |
| `AIConfigurationError`, `AIAuthenticationError` | Check deployment settings, the selected Entra identity and its Azure OpenAI role. |
| `AIRequestError` | Check caller input, ceiling, parameters and the deployment's supported features. |
| `AIFilteredError` | The provider filtered the prompt or response, or the model refused. Use the feature's policy handling. |
| `AIResponseError` | Empty, truncated, malformed or schema-invalid output. |
| `AITimeoutError`, `AIRateLimitError`, `AIUnavailableError` | Transient failure. The exception may carry `retry_after` in seconds. |

The service owns inference retries and disables the SDK retry loop. It retries
transient errors with exponential backoff and jitter. It honours provider
retry delays up to five seconds and returns longer delays to the caller.
Application Insights receives the Functions' Python logs. Look for
`ai_request`, `ai_retry` and `ai_rate_limit` with the operation, deployment,
correlation UUID, duration, outcome and token counts where available. Use
the invocation UUID or a non-player job UUID for correlation.

Earl's queue handler should load any required data by job ID, check whether the
job already completed, then call the service directly within the worker:

```python
evaluation = get_ai_service().generate_structured(
    job_prompt, EvaluationResult, max_output_tokens=350,
    correlation_id=job_id,  # UUID assigned to the evaluation job
)
```

Persist the result idempotently using the same job ID. On transient failure,
let the queue's bounded retry policy redeliver the message or defer it using
the rate-limit hint. Include the service's request attempts when setting the
queue retry budget. Handle filtered, invalid and configuration failures as
terminal job outcomes. Job storage and poison-message handling belong to the
queue implementation.

## Usage telemetry

Pass a constant `feature="..."` label to any service method to split usage by
feature, and call `record_ai_fallback(feature, error, correlation_id)` when a
feature serves non-AI content. See [Monitoring and diagnostics](monitoring.md)
for the contract, dashboard and queries.

## Verification

Run the credit-free suite from `backend`:

```powershell
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
```

For a live developer check, run `az login` and export the endpoint, deployment
names and `AZURE_OPENAI_AUTH_MODE=azure_cli` to the test process. Leave the
managed identity client ID empty. Core Tools loads `local.settings.json` for
the Functions host. A standalone pytest process needs those values exported
explicitly. The live tests make one text call, one structured call and one
embedding call, plus configured retries on transient errors. Use an output
ceiling of at least 64 for the probes.

```powershell
$env:RUN_AZURE_OPENAI_LIVE_TESTS = '1'
$aiPreviousRetries = $env:AZURE_OPENAI_MAX_RETRIES
$env:AZURE_OPENAI_MAX_RETRIES = '0'
try {
    python -m pytest -q -s tests/test_ai_live.py -k 'not structure'
    if ($LASTEXITCODE -ne 0) { throw 'Text or embedding check failed.' }
    Start-Sleep -Seconds 62
    python -m pytest -q -s tests/test_ai_live.py -k structure
    if ($LASTEXITCODE -ne 0) { throw 'Structured check failed.' }
} finally {
    Remove-Item Env:RUN_AZURE_OPENAI_LIVE_TESTS
    $env:AZURE_OPENAI_MAX_RETRIES = $aiPreviousRetries
}
```

After an approved deploy, enable `AZURE_OPENAI_ENABLE_SMOKE_CHECK=1` on the
Function App. An operator with the existing host master key can send
`POST /api/health/ai?check=structured` and
`POST /api/health/ai?check=embedding` with the key in the `x-functions-key`
header. Each POST runs one fixed probe. For an additional plain-text check,
wait at least 60 seconds after the structured call and use `check=text`.
A 200 from each deployment confirms runtime managed identity access. The
embedding check also returns its dimension. A 503 includes a safe failure code.
Record the tested revision, timestamp and outcome.
[Azure Functions HTTP authorization](https://learn.microsoft.com/en-us/azure/azure-functions/functions-bindings-http-webhook-trigger#authorization-level).

Mocked tests cover the SDK request contract and failure handling. The developer
test verifies the configured live model deployments with the CLI identity.
Only a successful probe from the deployed Function App verifies its runtime
managed identity.

On 26 December 2026, the Azure CLI identity passed all three live probes in
Sweden Central. The chat deployment returned text and valid structured JSON.
The embedding deployment returned 1,536 dimensions. The backend regression
suite passed 359 tests with live calls disabled. After deployment, both
authenticated probes to the Function App, `check=structured` and
`check=embedding`, returned HTTP 200 using its user-assigned managed identity.
