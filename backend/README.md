# ChaosComposer backend

Python 3.14 Azure Functions API for the ChaosComposer multiplayer music game.

See the [shared AI service guide](../docs/ai-infrastructure.md) for the Python contract and Azure OpenAI setup.
See [monitoring and diagnostics](../docs/monitoring.md) for the dashboard, queries and alerts.

New user-submitted prompts require the existing Azure AI chat configuration for
server-side moderation before acceptance. Checking failures do not admit user
text; existing deadline fallback prompts still allow recovery. See the
[prompt moderation guide](../docs/ai-prompt-moderation.md) for policy, error codes,
tests and the explicitly enabled live smoke/benchmark commands.

## Run locally on Windows

Install CPython 3.14, Azure Functions Core Tools v4 with Python 3.14 support,
and Azurite. Run these commands from `backend` in PowerShell.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python --version
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
if (!(Test-Path local.settings.json)) {
    Copy-Item local.settings.example.json local.settings.json
}
```

Create a fresh environment if `.venv` was created with a different Python
version. Keep `local.settings.json` and any `.env` files out of Git.

Start Azurite in one terminal and the Functions host in a second terminal
with the virtual environment active. Core Tools disables HTTP authorization
by default. Use `--enableAuth` to test protected routes.

```powershell
# Terminal 1, in backend
azurite --location .venv/azurite-data
# Terminal 2, in backend with .venv activated
func start --enableAuth
# Terminal 3
Invoke-RestMethod http://127.0.0.1:7071/api/health
```

Confirm that Core Tools reports `Found Python version 3.14.x`. If it selects
an older version, use `Get-Command python, python3, py` to check which
interpreter or launcher takes precedence in the terminal. Check Windows
**Settings** → **Apps** → **Advanced app settings** → **App execution aliases**
if one of those commands resolves to an older Windows Apps alias.

Health, API docs and the test suite run without Azure access. To exercise
Cosmos locally, run `az login` and use an Azure CLI identity with a Cosmos DB
for NoSQL data-plane assignment on the target container. A Data Reader role
is sufficient for read-only development. Only run live storage checks
deliberately against the existing Serverless account.

| Setting | Local development | Existing Function App |
| --- | --- | --- |
| `COSMOS_AUTH_MODE` | `azure_cli` | `managed_identity` |
| `COSMOS_ENDPOINT` | `https://cosmos-groupt-chaoscomposer-dev.documents.azure.com` (no `:443` port) | Account HTTPS URI without port |
| `COSMOS_DATABASE_NAME` | `chaoscomposer` | `chaoscomposer` |
| `COSMOS_CHAINS_CONTAINER` | `gameState` | `gameState` |
| `AZURE_CLIENT_ID` | Leave empty | Client ID of `func-groupt-chaoscomposer-dev-uami` |
| `AzureSignalRConnectionString` | Optional for polling-only development; required for live SignalR | Connection string of `signalr-groupt-chaoscomposer-dev` |

The example leaves the Cosmos endpoint, database and container empty. Set them explicitly in your ignored local.settings.json before connecting to shared cloud development resources. Leave them empty for liveness-only local development.
The Cosmos repository requires explicit settings and uses Entra ID. Local
host storage uses `UseDevelopmentStorage=true` with Azurite.

To grant your local `az login` user Cosmos DB data-plane access (resource-group
IAM roles alone do not grant Cosmos NoSQL read/write access):

```powershell
# Confirm you are on the team's Azure for Students subscription
az account list -o table
az account set --subscription "<SubscriptionId>"

# Grant Cosmos DB Built-in Data Contributor on gameState
$PRINCIPAL_ID = az ad signed-in-user show --query id -o tsv
az cosmosdb sql role assignment create `
  --account-name cosmos-groupt-chaoscomposer-dev `
  --resource-group rg-groupt-chaoscomposer-dev `
  --role-definition-id 00000000-0000-0000-0000-000000000002 `
  --principal-id "$PRINCIPAL_ID" `
  --scope "/dbs/chaoscomposer/colls/gameState"

```

If live SignalR is needed locally, privately copy the existing service's
connection string from its Keys page into the ignored `local.settings.json`.
For unit tests and polling-only frontend development, no SignalR credentials are needed.

For the frontend, run `cd frontend; npm ci` before `npm run build` or `npm test` so `@microsoft/signalr`, `@testing-library/react`, and `jsdom` are installed.

## HTTP routes

- `GET /api/health` is public and checks API liveness.
- `GET /api/health/cosmos` requires a function key. It checks access to
  container metadata and verifies the `/roomId` partition. A 503 indicates
  a configuration, permission or storage failure. Operator logs contain the
  diagnostic message.
- `GET /api/docs` and `GET /api/openapi.json` are public. The API generates the
  OpenAPI schema from route metadata at runtime. Gameplay routes are implemented;
  use the authenticated room-scoped negotiate and subscribe routes for SignalR.

The chain comparison, reveal schedule and AI commentary are described in
[Musical evolution reveal](../docs/musical-evolution.md).

The repository handles conditional updates for a single chain. Submission IDs
are scoped to that chain. Keep the same ID, player, round and pattern when
retrying after an ambiguous result. Room membership, phase and assignment
checks are enforced on gameplay routes. Conditional room updates reconcile
existing chain contributions; the timer recovers expired rounds and interrupted
transitions. Fallback prompts and pattern stages are explicitly flagged in storage
and reveal responses, while active assignments retain their existing shape.


## Deploy to the existing Azure development app

Follow the [Azure setup and deployment runbook](../docs/azure-setup.md) after
team review and approval. It covers the existing Flex Consumption Function App,
SignalR, static website hosting, clean committed-source packaging, CORS,
verification and rollback. Use the approved Git revision and remote build.

Local automated tests use in-memory repositories and mocked Azure services.
The timer uses the same reconciliation as gameplay submissions and expired
authenticated state refreshes; it requires no additional cloud service.
