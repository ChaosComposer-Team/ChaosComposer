<div align="center">

# 🎼 ChaosComposer

### Pass the music. Twist the melody. Reveal the chaos.

**A cloud-native multiplayer music game where every round transforms the composition.**

![Project Status](https://img.shields.io/badge/Status-Deployed%20Prototype-16A34A?style=for-the-badge)
![Python](https://img.shields.io/badge/Python-3.14-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Azure](https://img.shields.io/badge/Microsoft-Azure-0078D4?style=for-the-badge)
![React](https://img.shields.io/badge/React-TypeScript-149ECA?style=for-the-badge&logo=react&logoColor=white)

**[Play ChaosComposer](https://chaoscomposer-team.github.io/ChaosComposer/)**


</div>

---

## The concept

**ChaosComposer** combines collaborative music creation with the unpredictability of a party game. Groups of **3–6 players** transform musical ideas across a sequence of rounds, often without knowing the original inspiration.

Each player begins with a prompt or a secret creative challenge. Prompts become musical compositions, compositions pass between players, and each contributor reinterprets the version they receive. The game concludes with a shared reveal of how each musical idea evolved, followed by guessing, voting and awards.

**The goal isn't a perfect song. It's discovering how far an idea can travel.**

## The experience

- **Private multiplayer rooms** — room codes, readiness, host controls and reconnectable sessions.
- **Configurable gameplay** — player-generated prompts or AI-hosted secret challenges, configurable composition lengths and relay circles.
- **In-browser music studio** — multi-bar sequencing, pitched melodies, bass, percussion, instrument presets, editable AI starter compositions and immediate playback.
- **Simultaneous musical chains** — server-coordinated rounds, automatic rotation and versioned contributions.
- **Real-time communication** — room-scoped updates, moderated chat, automatic reconnection and polling fallback.
- **Shared final reveal** — [synchronised playback of musical versions](docs/musical-evolution.md), AI evolution commentary, prompt guessing and the original prompt reveal.
- **Voting and awards** — community ratings, favourite guesses, semantic similarity scores and final rankings.
- **AI prompt matching** — an optional [evaluation of how closely each final composition fits its original prompt](docs/prompt-matching.md).

## Cloud-native by design

ChaosComposer separates latency-sensitive browser interaction from shared game coordination and background AI processing. Musical compositions are stored as structured patterns rather than uploaded audio recordings. The browser renders audio locally using the Web Audio API, synthesis and bundled instrument samples.

```mermaid
flowchart TB
    Hosting["GitHub Pages<br/>Static frontend hosting"] -->|HTTPS| Browser["Player browser<br/>React · TypeScript · Web Audio API"]

    subgraph Azure["Microsoft Azure"]
        Functions["Azure Functions<br/>Python 3.14 · Flex Consumption<br/>HTTP, queue and timer triggers"]
        SignalR["Azure SignalR<br/>Real-time notifications"]
        Cosmos[("Azure Cosmos DB<br/>Room state, versions and results")]
        Queue["Azure Queue Storage<br/>AI jobs and poison queue"]
        AI["Azure OpenAI<br/>GPT-4.1-mini<br/>text-embedding-3-small"]
        Monitor["Azure Monitor / Application Insights<br/>Telemetry and cost estimates"]

        Functions -->|Game events| SignalR
        Functions <-->|Reads / ETag writes| Cosmos
        Functions <-->|Enqueue / trigger| Queue
        Functions <-->|AI requests / responses| AI
        Functions -.->|Telemetry| Monitor
    end

    Browser <-->|REST API| Functions
    SignalR -->|Real-time events| Browser

    classDef client fill:#EDE9FE,stroke:#8B5CF6,color:#1E293B
    classDef compute fill:#DBEAFE,stroke:#3B82F6,color:#1E293B
    classDef data fill:#DCFCE7,stroke:#16A34A,color:#1E293B
    classDef async fill:#FFEDD5,stroke:#EA580C,color:#1E293B
    classDef intelligence fill:#F3E8FF,stroke:#9333EA,color:#1E293B
    classDef neutral fill:#F1F5F9,stroke:#64748B,color:#1E293B

    class Browser client
    class Functions,SignalR compute
    class Cosmos data
    class Queue async
    class AI intelligence
    class Hosting,Monitor neutral
```

*Implemented runtime architecture. Cloud services coordinate shared state and AI workloads; musical rendering takes place in the browser.*

### Technology stack

| Layer | Technology | Role |
|---|---|---|
| Frontend | React, TypeScript, Vite, GitHub Pages | Browser interface and static application hosting |
| Audio | Web Audio API | Local composition playback, synthesis and sample playback |
| Backend | Python 3.14, Azure Functions Flex Consumption | Server-authoritative HTTP APIs, queue workers and recovery timers |
| Persistence | Azure Cosmos DB for NoSQL | Room-partitioned game state, version histories, votes and AI job records |
| Real-time messaging | Azure SignalR Service | Room-scoped events and live synchronisation |
| Background processing | Azure Queue Storage | Asynchronous AI evaluation, redelivery and poison queues |
| Artificial intelligence | Azure OpenAI GPT-4.1-mini and text-embedding-3-small | Prompt generation, moderation, semantic guessing, AI starters and musical analysis |
| Security | Microsoft Entra managed identities, scoped player credentials | Service access and room-level authorisation |
| Observability | Azure Monitor, Application Insights, Log Analytics | Performance, operational alerts and estimated per-game costs |
| Engineering | GitHub Actions, pytest, Vitest, ESLint, Bicep | Automated testing, deployment and monitoring infrastructure as code |

## Engineering principles

- **Server-authoritative state:** game rules, round transitions and hidden information are controlled by the backend. SignalR notifications prompt clients to retrieve current state rather than acting as the source of truth.
- **Concurrency-aware persistence:** room-based partitioning, ETag conditional writes and idempotent submissions protect against lost updates and duplicate contributions.
- **Elastic compute:** stateless Azure Functions support independent request execution and horizontal scaling. The multi-room load tester measures throughput, latency, errors and completed composition stages.
- **Resilient background processing:** durable job records, conditional worker claims, outbox recovery, bounded retries and poison queues handle redelivery and partial failures.
- **Reliable real-time interaction:** authenticated room subscriptions, version filtering, automatic reconnection and HTTP polling fallback recover missed notifications.
- **Grounded AI:** structured responses, deterministic musical feature extraction and validation constrain model-generated analysis. Interactive AI requests and asynchronous evaluation share a backend AI service.
- **Secure and observable services:** managed identities protect Cosmos DB and Azure OpenAI access; telemetry tracks dependency performance, AI token usage, queue processing and estimated costs.

## Getting started

### Play online

Open the **[deployed application](https://chaoscomposer-team.github.io/ChaosComposer/)**, create a room and share its code with your friends.

### Local development

**Prerequisites:** Python 3.14, Azure Functions Core Tools v4, Azure CLI, Node.js 22.22.2 (or a compatible release), and authorised access to the required Azure resources. See [Azure setup](docs/azure-setup.md) and [AI infrastructure](docs/ai-infrastructure.md) for configuration and permissions.

From the repository root, start the backend:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (-not (Test-Path local.settings.json)) {
    Copy-Item local.settings.example.json local.settings.json
}
az login
```

Configure the local settings with the appropriate Azure development resources and authentication mode. Start Azurite if using local development storage. Do not commit local settings, access tokens or service connection strings.

```powershell
func start
```

In a separate terminal, start the frontend:

```bash
cd frontend
npm ci
npm run dev
```

Open the URL printed by Vite (normally `http://localhost:5173`).

### Tests and build

Run backend tests from `backend/` and frontend checks from `frontend/`:

```bash
# Backend
python -m pytest -q

# Frontend
npm test
npm run lint
npm run build
```

Azure deployment is documented in [Azure setup](docs/azure-setup.md). GitHub Actions automates validation and deployment of the frontend and backend.

## Documentation

| Document | Contents |
|---|---|
| [AI infrastructure](docs/ai-infrastructure.md) | Shared Azure OpenAI service and model configuration |
| [AI prompts](docs/ai-prompts.md) | AI prompt suggestions and secret challenges |
| [Musical pattern format](docs/musical-pattern-v2.md) | Structured compositions and versioning |
| [Musical evolution](docs/musical-evolution.md) | Shared playback and grounded AI commentary |
| [Prompt matching](docs/prompt-matching.md) | Musical prompt evaluation and its limitations |
| [Azure setup](docs/azure-setup.md) | Azure resource provisioning, deployment and configuration |
| [Monitoring](docs/monitoring.md) | Telemetry, alerts, scaling diagnostics and cost attribution |
| [Scaling results](docs/scaling-results.md) | Load testing results for 100 and 250 simultaneous games |
| [Backend](backend/README.md) | Backend-specific setup and development |

## Project status

**ChaosComposer is a deployed academic prototype.** Its core multiplayer gameplay, musical editor, shared reveal, voting, AI integrations and cloud monitoring are implemented. The project demonstrates cloud engineering rather than claiming production readiness. Cloud service quotas, cold starts, variable AI responses and recovery overhead remain relevant limitations.
