# P3 Contractual Framework — Application Scalability & Load Testing

This document defines the strict black-box contract for **P3 (Application scalability & performance testing)**.
Contract tests must be written solely against this specification without inspecting implementation internals.

---

## 1. Azure Functions Concurrency & Scaling Configuration (`backend/host.json`)
`backend/host.json` must be valid JSON containing:
- `"version": "2.0"`
- `"functionTimeout"`: non-empty string (e.g. `"00:05:00"`)
- `"extensions"`: object containing `"http"` with:
  - `"maxConcurrentRequests"`: positive integer (`>= 10`)
  - `"maxOutstandingRequests"`: integer `>= maxConcurrentRequests`
  - `"dynamicThrottlesEnabled"`: boolean

---

## 2. Load Testing & Performance Benchmarking Module (`backend/load_test.py`)

### 2.1 Configuration (`LoadTestConfig`)
Dataclass or Pydantic model with fields:
- `rooms: int = 3` (`>= 1`)
- `players_per_room: int = 3` (`3 <= players_per_room <= 6`)
- `relay_circles: int = 1` (valid for `players_per_room`: `1..3` for 3–4 players, `1..2` for 5–6 players)
- `game_mode: str = "player_created"` (`"player_created"` or `"ai_secret"`)
- `max_workers: int = 8` (`>= 1`)
- Invalid values (`rooms < 1`, `players_per_room < 3` or `> 6`, invalid `relay_circles` for `players_per_room`, invalid `game_mode`, or `max_workers < 1`) must raise `ValueError`.

### 2.2 Metrics & Report (`RequestSample`, `LoadTestReport`, `compute_percentile`, `summarize_samples`)
- `RequestSample(endpoint: str, status_code: int, latency_ms: float, ok: bool)`
- `compute_percentile(values: list[float], percentile: float) -> float`:
  - Returns `0.0` if `values` is empty.
  - Raises `ValueError` if `percentile < 0` or `percentile > 100`.
  - Returns the `percentile`-th percentile value (e.g. `95` for p95) within `[min(values), max(values)]`.
- `LoadTestReport` fields:
  - `rooms: int`
  - `players_per_room: int`
  - `simulated_players: int` (`rooms * players_per_room`)
  - `total_requests: int`
  - `successful_requests: int`
  - `failed_requests: int`
  - `error_rate: float` (`failed_requests / total_requests`, or `0.0` if `total_requests == 0`)
  - `duration_seconds: float`
  - `throughput_rps: float` (`total_requests / duration_seconds`, or `0.0` if `duration_seconds <= 0`)
  - `avg_latency_ms: float`
  - `p95_latency_ms: float`
  - `completed_rooms: int`
  - `endpoint_stats: dict[str, dict[str, float | int]]` (each endpoint key maps to `count`, `errors`, `avg_ms`, `p95_ms`)
  - `.to_dict() -> dict` returning a JSON-serialisable dictionary of all fields.
- `summarize_samples(samples: list[RequestSample], *, rooms: int, players_per_room: int, completed_rooms: int, duration_seconds: float) -> LoadTestReport`

### 2.3 Transports (`InProcessFunctionTransport`, `AzureHttpTransport`)
- `HttpTransport` interface:
  `request(method: str, path: str, *, headers: dict[str, str] | None = None, json_body: dict | None = None) -> tuple[int, dict | None]`
- `InProcessFunctionTransport(room_repo, chain_repo)`:
  - Routes `/api/sessions` HTTP paths directly to `function_app` handlers using the supplied `room_repo` and `chain_repo` (safe for concurrent multi-threaded calls across independent transport instances sharing the same repositories).
- `AzureHttpTransport(base_url: str, timeout_seconds: float = 15.0)`:
  - Sends real HTTP requests to `base_url` (used for live Azure deployment load tests).

### 2.4 Concurrent Multi-Room Runner (`run_load_test`)
- `run_load_test(config: LoadTestConfig, transport_factory: Callable[[], HttpTransport]) -> LoadTestReport`
- Runs `config.rooms` simulated rooms concurrently using up to `config.max_workers` workers.
- Each room executes the full multiplayer lifecycle:
  1. Create room (`POST /api/sessions`)
  2. Join `players_per_room - 1` players (`POST /api/sessions/{code}/players`)
  3. Mark all players ready (`PUT /api/sessions/{code}/players/me/ready`)
  4. Start game (`POST /api/sessions/{code}/start`) with `relay_circles=config.relay_circles` and `game_mode=config.game_mode`
  5. If `game_mode == "player_created"`, submit prompts for all players (`POST /api/sessions/{code}/prompts`)
  6. For each round `1 .. total_rounds`, fetch each player's assignment (`GET /api/sessions/{code}/assignment`) and submit a valid pattern (`POST /api/sessions/{code}/patterns`)
  7. Verify final room state (`GET /api/sessions/{code}`) reaches `"listening"`.
- Returns a `LoadTestReport` with accurate counts, latencies, throughput, error rate, and `completed_rooms == config.rooms` when all requests succeed.
