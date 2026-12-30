# ChaosComposer - Azure Setup and Team Handover

> Shared development infrastructure. **Do not commit credentials, Function keys, Cosmos connection strings, or local settings containing secrets.**

## 1. Azure resources

| Resource | Value |
| --- | --- |
| Subscription | `Azure for Students` |
| Resource group | `rg-groupt-chaoscomposer-dev` |
| Function App | `func-groupt-chaoscomposer-dev` |
| Function App hosting | Linux Flex Consumption, Python 3.14, Azure Functions v4 |
| Cosmos DB account | `cosmos-groupt-chaoscomposer-dev` |
| Cosmos DB API / capacity | NoSQL, serverless |
| Cosmos DB database | `chaoscomposer` |
| Cosmos DB container | `gameState` |
| Partition key | `/roomId` |
| SignalR Service | `signalr-groupt-chaoscomposer-dev` (`Free_F1`, `Serverless`) |
| Function managed identity | `func-groupt-chaoscomposer-dev-uami` (user-assigned) |
| Storage account | `rggrouptchaoscomposa3b8` (StorageV2, Standard_LRS) |
| Resource region | Germany West Central |

The Function App uses its **managed identity** for Cosmos DB access. That identity has the **Cosmos DB Built-in Data Contributor** data-plane role scoped to the `gameState` container. Teammates do **not** need to share or copy the managed identity's credentials.

## 2. API endpoints

**Base URL**

```text
https://func-groupt-chaoscomposer-dev-cke4ctd3aefgfjgq.germanywestcentral-01.azurewebsites.net/api
```

**Public health check**

```text
GET /api/health
```

Expected successful response:

```json
{"status":"ok","service":"ChaosComposer API"}
```

**Cosmos DB readiness check**

```text
GET /api/health/cosmos
```

This endpoint requires an Azure Functions **function key**, supplied securely in the `x-functions-key` header. Do not commit, paste in public chats, or place this key in frontend source code.

Expected successful response (with a valid key):

```json
{"status":"ok","dependency":"cosmos"}
```

The 18 December audit verified both endpoints live. The deployed API was older than current main; deploy the approved integrated version and repeat the checks below.

## 3. Backend structure and configuration

The Azure Functions project lives in **`backend/`**, not the repository root.

```text
CloudGroupT/
├── backend/
│   ├── function_app.py
│   ├── host.json
│   ├── requirements.txt
│   ├── pattern_store.py
│   ├── models.py
│   └── .funcignore
├── frontend/
└── docs/
    └── azure-setup.md
```

Cloud Function App settings include these names:

| Setting | Cloud value / meaning |
| --- | --- |
| `COSMOS_AUTH_MODE` | `managed_identity` |
| `COSMOS_ENDPOINT` | `https://cosmos-groupt-chaoscomposer-dev.documents.azure.com` |
| `COSMOS_DATABASE_NAME` | `chaoscomposer` |
| `COSMOS_CHAINS_CONTAINER` | `gameState` |
| `AZURE_CLIENT_ID` | Client ID of the user-assigned managed identity. Retrieve securely from Azure when needed. |
| `AzureSignalRConnectionString` | Existing SignalR service connection string, stored securely in Function App settings. |

`COSMOS_ENDPOINT` must be a plain HTTPS account URL, **without `:443` or a trailing slash**. Other Function host settings (including storage and monitoring) are managed in Azure. Never overwrite cloud application settings with local development settings during deployment.

For local development, see `backend/local.settings.example.json` and the backend README. Keep any actual `local.settings.json` out of Git. Developers may need their own Azure sign-in and suitable access to test Cosmos DB locally; the cloud Function's managed identity does not automatically give every developer permission.

## 4. Backend deployment

### Automatic deployment from GitHub Actions

On every push to the team repository's `main` branch, **Backend CI** tests the
backend and saves the tested revision as the `chaoscomposer-backend` artifact.
Once enabled, its deploy job publishes that package to the existing Azure
Function App and checks `/api/health`. Deployments are serialized, and a
revision superseded before its deploy job starts is skipped. Pull requests
run tests without deploying.

An Azure maintainer sets up deployment once, in an agreed team deployment
window.

1. Use a dedicated user-assigned managed identity for GitHub deployment.
   Add a federated credential for organization `ChaosComposer-Team` (ID
   `372858917`), repository `ChaosComposer` (ID `1435859404`), and branch
   `main`. The subject must match the GitHub OIDC claim:
   `repo:ChaosComposer-Team@372858917/ChaosComposer@1435859404:ref:refs/heads/main`.
   Assign
   **Website Contributor** scoped to `func-groupt-chaoscomposer-dev`.
   [Microsoft's Azure Functions OIDC setup](https://learn.microsoft.com/azure/azure-functions/functions-how-to-github-actions)
2. In the team repository's **Settings → Secrets and variables → Actions →
   Variables**, set `AZURE_BACKEND_CLIENT_ID`, `AZURE_BACKEND_TENANT_ID`, and
   `AZURE_BACKEND_SUBSCRIPTION_ID` to the deployment identity's client,
   tenant, and subscription IDs.
3. Set `CHAOSCOMPOSER_AZURE_BACKEND_DEPLOY_ENABLED` to `true` and run
   **Backend CI** against `main` with **Run workflow**. Verify the Azure
   deploy and health check in the workflow run.

Set the enable variable to `false` to pause future automated deployments.
An in-progress deployment is unaffected. The Function App continues to use
its existing runtime identity and configuration.

### Manual deployment and recovery (PowerShell)

Perform these actions after review and merge, when the group agrees on a
deployment window. No Azure changes are necessary for local unit tests.

### 4.1 Review and identify the release

Run Python 3.14 backend tests and dependency checks, then frontend
`npm ci`, `npm test`, `npm run lint` and `npm run build` using Node 22.22.2
or a compatible newer release. Merge reviewed changes to main first. Confirm
no active shared game or concurrent deployment.

On the Windows x64 development workstation, if `npm config get os` still
reports `linux`, use `npm ci --os=win32 --cpu=x64` to install the correct
native build dependencies and run the checks with the compatible Node runtime.

From the repository root, using the approved main commit:

```powershell
az account show --query '{name:name,state:state}' -o table
az account set --subscription "Azure for Students"
$rg = 'rg-groupt-chaoscomposer-dev'
$app = 'func-groupt-chaoscomposer-dev'
$signalr = 'signalr-groupt-chaoscomposer-dev'
$storage = 'rggrouptchaoscomposa3b8'
$commit = git rev-parse HEAD
$hostname = az resource show -g $rg -n $app --resource-type Microsoft.Web/sites --query properties.defaultHostName -o tsv
$apiBase = "https://$hostname/api"
```

Confirm that the hostname matches the Function App's Overview page. Record
the approved Git commit and retain its archive as a rollback candidate.
Use Flex Consumption deployment diagnostics to identify the previous
successful deployment. Obtain its actual package or known source revision
if available. The current live deployment is not known to match a particular
Git commit.

Existing Azure Functions, Cosmos data roles, identity-based host storage
settings and runtime are already configured. Verify health instead of
recreating resources or reapplying settings.

### 4.2 Package and deploy the reviewed backend

The following archive includes committed Python modules (including
`game/`), `host.json` and pinned requirements. The test tree, scripts, load tester,
local settings, virtual environments, caches, ZIPs and frontend are excluded.
Check the listing before uploading.

```powershell
$package = Join-Path $env:TEMP "chaoscomposer-$($commit.Substring(0,12)).zip"
git archive --format=zip "--output=$package" "$($commit):backend" -- '*.py' ':(exclude)tests/**' ':(exclude)scripts/**' ':(exclude)load_test.py' host.json requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Backend archive failed.' }
python -m zipfile -l $package
az functionapp deployment source config-zip -g $rg -n $app --src $package --build-remote true
if ($LASTEXITCODE -ne 0) { throw 'Backend deployment failed. Inspect Flex deployment diagnostics.' }
```

The ZIP must have `host.json`, `function_app.py`, `requirements.txt` and the
runtime modules at the root. Remote
build installs the pinned Python dependencies for Linux. Flex runs the
package from its existing deployment blob container.
[Microsoft Flex deployment](https://learn.microsoft.com/azure/azure-functions/flex-consumption-how-to#deploy-your-code-project).

Check that the registered functions include `process_expired_games`,
`lobby_negotiate` and `lobby_subscribe`, with no legacy `negotiate` function.

```powershell
az functionapp function list -g $rg -n $app --query '[].name' -o tsv
Invoke-RestMethod "$apiBase/health"
$spec = Invoke-RestMethod "$apiBase/openapi.json"
$spec.paths.PSObject.Properties.Name
```

Confirm a POST to the retired `/api/negotiate` path returns 404 before
enabling SignalR. The new room-scoped negotiation requires a member token
and matching player ID. If the older deployment remains active, stop here
and resolve the deployment before connecting SignalR.

### 4.3 Configure the existing SignalR service

In Azure Portal, open the existing SignalR service and confirm Serverless
mode and Free_F1. Under **Keys**, copy its primary connection string
privately. In the existing Function App, open **Settings → Environment
variables → App settings** and add **AzureSignalRConnectionString** with
that value, then save. Keep all existing Cosmos, managed identity and host
storage settings. Do not print or commit the connection string, and never
copy it into the frontend.

The resource already exists. Only deployment/configuration and browser
origin setup are needed. Confirm:

```powershell
Invoke-RestMethod "$apiBase/realtime/status"
```

Expected response: `{"enabled":true}`. The frontend connects to the
authenticated room-scoped route. Gameplay notifications use the existing
room-scoped SignalR REST service; an unavailable service leaves HTTP
progression and browser polling operational.

### 4.4 Enable frontend hosting and configure allowed origins

The live frontend deploys automatically to **GitHub Pages**
(`https://chaoscomposer-team.github.io/ChaosComposer/`) via
`.github/workflows/pages-deploy.yml`. The Azure Storage `$web` static website
steps below are retained only as an optional alternative.

The subscription's permitted regions (Germany West Central, Switzerland
North, Norway East, Sweden Central and Denmark East) did not overlap
the available Static Web Apps regions during the audit. Reuse the existing
StorageV2 account in Germany West Central. Azure serves only the public
assets uploaded to the `$web` container through the static website endpoint;
the private Functions storage containers retain their existing settings.
Do not enable account-wide anonymous blob access.
[Microsoft Storage static website hosting](https://learn.microsoft.com/azure/storage/blobs/storage-blob-static-website).

Enable static website hosting on the storage account, using
`index.html` as the index document. This can also be done in the Portal
under **Data management → Static website**.

```powershell
az storage blob service-properties update --account-name $storage --auth-mode login --static-website true --index-document index.html
$site = az storage account show -g $rg -n $storage --query primaryEndpoints.web -o tsv
$origin = $site.TrimEnd('/')
az functionapp cors add -g $rg -n $app --allowed-origins $origin
az signalr cors update -g $rg -n $signalr --allowed-origins $origin
```

These are exact HTTPS origins, without path or trailing slash. SignalR
CORS update replaces its wildcard origin list; include any other required,
approved teammate frontend origins in the same command. Keep the existing
Azure Portal Function App origin. For direct local Vite development, add
`http://localhost:5173` (or the actual Vite URL) to both origin lists only
while required. The client sends player tokens in headers and does not
require cross-origin cookies.

Enabling hosting requires storage service configuration access. Uploading
requires blob data write permission on `$web`; Azure management roles alone
may be insufficient. Ask the resource owner only if the existing account's
permissions deny these operations. Do not change access to unrelated
containers or grant Cosmos access keys.

### 4.5 Build and publish the frontend

Run from the repository root, using the approved code and the public API URL
confirmed above. The build embeds this base URL (exactly one `/api` suffix).
Local `.env.local` remains separate and can be omitted. The install command
below targets Windows x64; on macOS or Linux run `npm ci` for the native platform.

```powershell
Push-Location frontend
try {
    $env:VITE_API_BASE_URL = $apiBase
    npm ci --os=win32 --cpu=x64
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    npm run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    az storage blob upload-batch --account-name $storage --auth-mode login --destination '$web' --source dist --overwrite true
    if ($LASTEXITCODE -ne 0) { throw 'Frontend upload failed.' }
} finally {
    Remove-Item Env:VITE_API_BASE_URL -ErrorAction SilentlyContinue
    Pop-Location
}
```

Only production files from `dist` are uploaded. Keep previous hashed assets
until browsers with cached HTML have refreshed. All page navigation is
currently React state at the root document; same-tab refresh uses
sessionStorage credentials. No API secrets or player tokens are built into
the assets.

Storage request, capacity and bandwidth charges may apply. The Free SignalR
tier supports up to 20 connections and 20,000 messages daily; a single
four-to-six-player coursework game fits those limits. The timer adds regular
Function invocations and a bounded Cosmos query even when the game is idle;
monitor Functions usage and Cosmos request units during the hosted trial.

### 4.6 Verify deployment and timeout processing

Use the public health endpoint and the function-key-protected Cosmos check
in section 2. Retrieve the readiness key privately through the Portal;
enter it without echoing it:

```powershell
Invoke-RestMethod "$apiBase/health"
$key = Read-Host 'Cosmos readiness function key' -AsSecureString
try {
    $value = [Net.NetworkCredential]::new('', $key).Password
    Invoke-RestMethod "$apiBase/health/cosmos" -Headers @{'x-functions-key'=$value} -MaximumRedirection 0
} finally {
    Remove-Variable key,value -ErrorAction SilentlyContinue
}
Invoke-RestMethod "$apiBase/realtime/status"
Invoke-WebRequest $site | Select-Object StatusCode
```

Expect HTTP 200 for the authorized readiness check and site, and
`enabled: true` for realtime status. Verify that unauthenticated readiness
and negotiation requests cannot retrieve credentials.

In Function App Monitor or Application Insights, confirm
`process_expired_games` executes approximately every 15 seconds. Flex
Consumption supports timer triggers with the existing Functions extension
bundle. The timer uses the existing identity-based host storage lock;
verify the host-storage identity has the **Storage Blob Data Owner** role
if the timer fails to start. Existing Cosmos Data Contributor rights allow
the timer's targeted, bounded room query and conditional updates. Do not
grant further roles unless diagnosing a real missing permission.
[Microsoft timer trigger and storage requirements](https://learn.microsoft.com/azure/azure-functions/functions-bindings-timer).

The read-only implementation checks confirmed that the existing user-assigned
identity already has Storage Blob Data Owner on the host storage account and
that the Cosmos container uses consistent indexing including the deadline path.
No new role assignment or index is expected for the timer.

During an agreed hosted test, create a fresh test room using four independent
browser sessions. Check readiness, prompt validation, same-tab refresh,
waiting counts, assignment rotation, later-round hidden prompts,
reconnection and completion. Leave one prompt unsubmitted and one composing
round unsubmitted, then disconnect all browsers; after the deadline and
next timer invocation, reconnect and check the server advanced with marked
fallbacks. Verify round 1 uses a silent pattern and subsequent rounds carry
the previous pattern forward unchanged. Final reveal API must reject early
requests and show fallback metadata only after completion. Use only test
rooms created for this verification and coordinate with teammates.

### 4.7 Recovery and rollback

If deployment fails, inspect **Diagnose and solve problems → Flex Consumption
Deployment** and the application logs. Check the ZIP layout, remote build
result, runtime and trigger registration. If a rollback is needed, remotely
build and deploy the preserved last-known-good package or verified source
revision. Do not assume the original live deployment matched any specific
commit. Restore the previous allowed origins or configuration only if
required, without printing secrets; if rolling back to a build with the
unauthenticated legacy negotiation route, disable that route or disconnect
SignalR before making the old release available. Do not roll back the
database or overwrite existing game data. Confirm both health checks and
trigger registration after recovery. The new fallback metadata is additive
and older chain records remain readable.

## 5. Shared data and API contracts

The Cosmos container currently uses `/roomId` as its partition key. For consistent integration, agree across the team on common identifiers:

- `roomId` - room and partition identity
- `playerId` - player identity within a room
- `promptId` - prompt identity
- `chainId` - musical chain identity
- `phase` - game phase
- `roundNumber` - turn/round tracking

**Do not treat these names as a complete, final schema.** Agree on document types, ownership, validation rules, authorization, and endpoint contracts before merging changes to shared models or APIs.

Suggested ownership boundaries from the team plan:

- Room management: room creation, retrieval, capacity
- Player/lobby: joining, leaving, roster, readiness
- Prompts: submission, validation, **initial** prompt/chain assignment and prompt visibility
- Game engine: game phases and **subsequent** round rotations
- Pattern storage: musical contribution persistence and version history

## 6. Access and security

- Team members should use **their own Azure accounts**. Grant only required roles through **Resource group > Access control (IAM)**, subject to subscription permissions.
- Azure resource management permissions and **Cosmos DB data-plane access** are separate. Reader access does not automatically permit reading or writing game data.
- Do not expose Function keys, connection strings, tokens, passwords, or sensitive settings in GitHub, frontend bundles, screenshots, or shared logs.
- Frontend code should use only explicitly public endpoints; backend-only keys and credentials stay server-side.
- Coordinate changes to cloud application settings, Cosmos container settings, and managed-identity permissions.

## 7. Quick verification after a deployment

1. Confirm Azure Activity / deployment output reports success.
2. Open the [public health check](https://func-groupt-chaoscomposer-dev-cke4ctd3aefgfjgq.germanywestcentral-01.azurewebsites.net/api/health).
3. If a backend database change was made, verify Cosmos readiness using a securely obtained Function key and the `x-functions-key` header.
4. Follow section 4.6 for realtime, frontend and timer checks. Coordinate a hosted multiplayer test.

**Maintainer note:** Update this document when the endpoint hostname, resource names, schema, access model, or deployment procedure changes.
