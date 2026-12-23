# P3 — Application Scalability & Performance Evaluation Plan

## 1. Statelessness Audit
All production HTTP and Timer Azure Functions in `backend/` are stateless:
- **Room & Game State:** Stored externally in Azure Cosmos DB (`cosmos_room_repository.py`, `gameplay_service.py`) using ETag / `state_version` optimistic concurrency control (`StaleRoomError` / `VersionConflict`). No game state is cached in local process memory.
- **Musical Chains:** Stored externally in Azure Cosmos DB (`pattern_store.py`). The only module-level global (`_cosmos_repository`) is a thread-safe singleton Cosmos DB client connection pool.
- **Real-Time Messaging:** Dispatched statelessly via the Azure SignalR REST API (`lobby_realtime.py`).

Because no game state is held in local memory, any Azure Functions instance can handle any request for any room without sticky sessions or cross-instance state corruption.

---

## 2. Concurrency & Scaling Configuration (`backend/host.json`)
`backend/host.json` configures HTTP concurrency for Azure Functions:
- `extensions.http.maxConcurrentRequests`: `100`
- `extensions.http.maxOutstandingRequests`: `200`
- `extensions.http.dynamicThrottlesEnabled`: `true`
- `functionTimeout`: `00:05:00`

---

## 3. Running Live Azure Scalability Experiments
> **Important:** Local in-process load tests verify functional concurrency and absence of state corruption, **not** cloud horizontal or vertical scaling. Live scaling numbers must be observed and measured against the deployed Azure environment.

### 3.1 Horizontal Scaling Test (Azure Functions Flex Consumption)
Run increasing concurrent room workloads against the deployed Azure URL while observing instance count and latency in **Azure Application Insights / Azure Monitor**:

```bash
cd backend
.venv/bin/python load_test.py --base-url https://<your-app>.azurewebsites.net --rooms 2 --players 3 --circles 1 --workers 4 --output results_2rooms.json
.venv/bin/python load_test.py --base-url https://<your-app>.azurewebsites.net --rooms 5 --players 4 --circles 1 --workers 8 --output results_5rooms.json
.venv/bin/python load_test.py --base-url https://<your-app>.azurewebsites.net --rooms 10 --players 4 --circles 1 --workers 12 --output results_10rooms.json
```

Record from each JSON report + Application Insights:
- Concurrent rooms & simulated players
- Average & 95th-percentile (p95) response times (`avg_latency_ms`, `p95_latency_ms`)
- Request throughput (`throughput_rps`)
- Error rate (`error_rate`)
- Observed Azure Functions instance count (scale-out behaviour)

### 3.2 Vertical Scaling Comparison (Flex Consumption Instance Memory)
Repeat the equivalent workload (e.g. `--rooms 5 --players 4 --circles 1`) under different Azure Functions Flex Consumption instance memory sizes (e.g. `2048 MB` vs `4096 MB`, or `512 MB` if supported for Python) and compare `avg_latency_ms`, `p95_latency_ms`, `throughput_rps`, cold-start impact, and cost trade-offs.
