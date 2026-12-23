import importlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from load_test import (  # noqa: E402
    InProcessFunctionTransport,
    LoadTestConfig,
    LoadTestReport,
    RequestSample,
    compute_percentile,
    run_load_test,
    summarize_samples,
)


def _import_in_memory_repos():
    candidate_modules = (
        "repositories",
        "repository",
        "storage",
        "store",
        "persistence",
        "db",
        "load_test",
    )
    for mod_name in candidate_modules:
        try:
            mod = importlib.import_module(mod_name)
        except ImportError:
            continue
        room_cls = getattr(mod, "InMemoryRoomRepository", None)
        chain_cls = getattr(mod, "InMemoryChainRepository", None)
        if room_cls is not None and chain_cls is not None:
            return room_cls, chain_cls
    raise ImportError(
        "Could not locate InMemoryRoomRepository and InMemoryChainRepository"
    )


InMemoryRoomRepository, InMemoryChainRepository = _import_in_memory_repos()


# ---------------------------------------------------------------------------
# 1. backend/host.json scaling / concurrency configuration
# ---------------------------------------------------------------------------


def test_host_json_concurrency_and_scaling_config():
    host_path = BACKEND_DIR / "host.json"
    assert host_path.is_file(), "backend/host.json must exist"

    raw = host_path.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert isinstance(data, dict)

    assert data.get("version") == "2.0"

    function_timeout = data.get("functionTimeout")
    assert isinstance(function_timeout, str)
    assert len(function_timeout.strip()) > 0

    extensions = data.get("extensions")
    assert isinstance(extensions, dict)

    http_cfg = extensions.get("http")
    assert isinstance(http_cfg, dict)

    max_concurrent = http_cfg.get("maxConcurrentRequests")
    assert isinstance(max_concurrent, int) and not isinstance(max_concurrent, bool)
    assert max_concurrent >= 10

    max_outstanding = http_cfg.get("maxOutstandingRequests")
    assert isinstance(max_outstanding, int) and not isinstance(max_outstanding, bool)
    assert max_outstanding >= max_concurrent

    dynamic_throttles = http_cfg.get("dynamicThrottlesEnabled")
    assert isinstance(dynamic_throttles, bool)


# ---------------------------------------------------------------------------
# 2. LoadTestConfig validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"rooms": 4, "players_per_room": 3, "relay_circles": 2},
        {
            "rooms": 2,
            "players_per_room": 6,
            "relay_circles": 2,
            "game_mode": "ai_secret",
        },
        {"rooms": 1, "players_per_room": 3, "relay_circles": 3},
        {"rooms": 1, "players_per_room": 4, "relay_circles": 3},
        {"rooms": 1, "players_per_room": 5, "relay_circles": 2},
        {"rooms": 1, "players_per_room": 6, "relay_circles": 1, "max_workers": 1},
    ],
)
def test_load_test_config_valid(kwargs):
    cfg = LoadTestConfig(**kwargs)
    assert cfg.rooms >= 1
    assert 3 <= cfg.players_per_room <= 6
    assert cfg.game_mode in ("player_created", "ai_secret")
    assert cfg.max_workers >= 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"rooms": 0},
        {"rooms": -1},
        {"players_per_room": 2},
        {"players_per_room": 7},
        {"players_per_room": 5, "relay_circles": 3},
        {"players_per_room": 6, "relay_circles": 3},
        {"players_per_room": 3, "relay_circles": 0},
        {"players_per_room": 3, "relay_circles": 4},
        {"game_mode": "invalid"},
        {"max_workers": 0},
        {"max_workers": -2},
    ],
)
def test_load_test_config_invalid_raises_value_error(kwargs):
    with pytest.raises(ValueError):
        LoadTestConfig(**kwargs)


# ---------------------------------------------------------------------------
# 3. compute_percentile and summarize_samples
# ---------------------------------------------------------------------------


def test_compute_percentile_empty_returns_zero():
    assert compute_percentile([], 0) == 0.0
    assert compute_percentile([], 50) == 0.0
    assert compute_percentile([], 95) == 0.0
    assert compute_percentile([], 100) == 0.0


@pytest.mark.parametrize("bad_percentile", [-1, -0.1, 100.1, 101])
def test_compute_percentile_invalid_raises_value_error(bad_percentile):
    with pytest.raises(ValueError):
        compute_percentile([10.0, 20.0, 30.0], bad_percentile)


def test_compute_percentile_known_distribution():
    values = [float(i) for i in range(1, 101)]
    p95 = compute_percentile(values, 95)
    assert isinstance(p95, float)
    assert 90.0 <= p95 <= 100.0

    p50 = compute_percentile(values, 50)
    assert 49.0 <= p50 <= 51.0

    p0 = compute_percentile(values, 0)
    assert 1.0 <= p0 <= 100.0

    p100 = compute_percentile(values, 100)
    assert 99.0 <= p100 <= 100.0

    assert compute_percentile([42.5], 95) == pytest.approx(42.5)


def test_summarize_samples_metrics_and_serialization():
    samples = [
        RequestSample(
            endpoint="POST /api/sessions",
            status_code=201,
            latency_ms=10.0,
            ok=True,
        ),
        RequestSample(
            endpoint="POST /api/sessions",
            status_code=201,
            latency_ms=30.0,
            ok=True,
        ),
        RequestSample(
            endpoint="GET /api/sessions/{code}",
            status_code=200,
            latency_ms=20.0,
            ok=True,
        ),
        RequestSample(
            endpoint="GET /api/sessions/{code}",
            status_code=500,
            latency_ms=40.0,
            ok=False,
        ),
    ]

    report = summarize_samples(
        samples,
        rooms=2,
        players_per_room=3,
        completed_rooms=2,
        duration_seconds=2.0,
    )

    assert isinstance(report, LoadTestReport)
    assert report.rooms == 2
    assert report.players_per_room == 3
    assert report.simulated_players == 6
    assert report.total_requests == 4
    assert report.successful_requests == 3
    assert report.failed_requests == 1
    assert report.error_rate == pytest.approx(0.25)
    assert report.duration_seconds == pytest.approx(2.0)
    assert report.throughput_rps == pytest.approx(2.0)
    assert report.avg_latency_ms == pytest.approx(25.0)
    assert 20.0 <= report.p95_latency_ms <= 40.0
    assert report.completed_rooms == 2

    assert "POST /api/sessions" in report.endpoint_stats
    post_stats = report.endpoint_stats["POST /api/sessions"]
    assert post_stats["count"] == 2
    assert post_stats["errors"] == 0
    assert post_stats["avg_ms"] == pytest.approx(20.0)
    assert 10.0 <= post_stats["p95_ms"] <= 30.0

    assert "GET /api/sessions/{code}" in report.endpoint_stats
    get_stats = report.endpoint_stats["GET /api/sessions/{code}"]
    assert get_stats["count"] == 2
    assert get_stats["errors"] == 1
    assert get_stats["avg_ms"] == pytest.approx(30.0)
    assert 20.0 <= get_stats["p95_ms"] <= 40.0

    as_dict = report.to_dict()
    assert isinstance(as_dict, dict)
    expected_keys = {
        "rooms",
        "players_per_room",
        "simulated_players",
        "total_requests",
        "successful_requests",
        "failed_requests",
        "error_rate",
        "duration_seconds",
        "throughput_rps",
        "avg_latency_ms",
        "p95_latency_ms",
        "completed_rooms",
        "endpoint_stats",
    }
    assert expected_keys.issubset(as_dict.keys())
    serialized = json.dumps(as_dict)
    assert isinstance(serialized, str)


def test_summarize_samples_empty():
    report = summarize_samples(
        [],
        rooms=1,
        players_per_room=3,
        completed_rooms=0,
        duration_seconds=0.0,
    )
    assert report.simulated_players == 3
    assert report.total_requests == 0
    assert report.successful_requests == 0
    assert report.failed_requests == 0
    assert report.error_rate == 0.0
    assert report.throughput_rps == 0.0
    assert report.avg_latency_ms == 0.0
    assert report.p95_latency_ms == 0.0
    assert report.completed_rooms == 0
    assert report.endpoint_stats == {}
    json.dumps(report.to_dict())


# ---------------------------------------------------------------------------
# 4. Concurrent multi-room end-to-end load tests
# ---------------------------------------------------------------------------


def test_run_load_test_concurrent_player_created():
    room_repo = InMemoryRoomRepository()
    chain_repo = InMemoryChainRepository()
    config = LoadTestConfig(
        rooms=4,
        players_per_room=3,
        relay_circles=1,
        game_mode="player_created",
        max_workers=4,
    )

    report = run_load_test(
        config,
        lambda: InProcessFunctionTransport(room_repo, chain_repo),
    )

    assert report.completed_rooms == 4
    assert report.simulated_players == 12
    assert report.failed_requests == 0
    assert report.error_rate == 0.0
    assert report.total_requests > 0
    assert report.successful_requests == report.total_requests
    assert report.throughput_rps > 0
    assert report.avg_latency_ms >= 0
    assert report.p95_latency_ms >= 0
    assert len(report.endpoint_stats) > 0
    for stats in report.endpoint_stats.values():
        assert stats["count"] > 0
        assert stats["errors"] == 0
    json.dumps(report.to_dict())


def test_run_load_test_concurrent_ai_secret():
    room_repo = InMemoryRoomRepository()
    chain_repo = InMemoryChainRepository()
    config = LoadTestConfig(
        rooms=3,
        players_per_room=4,
        relay_circles=2,
        game_mode="ai_secret",
        max_workers=3,
    )

    report = run_load_test(
        config,
        lambda: InProcessFunctionTransport(room_repo, chain_repo),
    )

    assert report.completed_rooms == 3
    assert report.simulated_players == 12
    assert report.failed_requests == 0
    assert report.error_rate == 0.0
    assert report.total_requests > 0
    assert report.successful_requests == report.total_requests
    assert report.throughput_rps > 0
    assert report.avg_latency_ms >= 0
    assert report.p95_latency_ms >= 0
    json.dumps(report.to_dict())


def test_concurrent_rooms_and_transports_no_state_corruption():
    room_repo = InMemoryRoomRepository()
    chain_repo = InMemoryChainRepository()

    # Create rooms concurrently across independent transport instances sharing repos
    def create_one(idx: int) -> str:
        transport = InProcessFunctionTransport(room_repo, chain_repo)
        status, body = transport.request(
            "POST",
            "/api/sessions",
            json_body={"player_name": f"Host{idx}"},
        )
        assert status in (200, 201)
        assert isinstance(body, dict)
        code = body.get("session_code") or body.get("code") or body.get("room_code")
        assert isinstance(code, str) and len(code) > 0
        return code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(create_one, range(6)))

    assert len(set(codes)) == 6, "Concurrent room creations must produce distinct codes"

    # Run a full multi-room load test on the same shared repositories afterwards
    config = LoadTestConfig(
        rooms=4,
        players_per_room=3,
        relay_circles=1,
        game_mode="player_created",
        max_workers=4,
    )
    report = run_load_test(
        config,
        lambda: InProcessFunctionTransport(room_repo, chain_repo),
    )
    assert report.completed_rooms == 4
    assert report.failed_requests == 0
    assert report.error_rate == 0.0
