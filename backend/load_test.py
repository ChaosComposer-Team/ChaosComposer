"""Multi-room load testing and performance benchmarking tool for ChaosComposer."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
import json
import math
import re
import time
from typing import Any, Callable, Protocol
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import azure.functions as func

from game.lifecycle import MAX_PLAYERS, MIN_PLAYERS, allowed_relay_circles
from gameplay_service import (
    InMemoryRoomRepository,
    default_secret_challenge_generator,
    execute_get_assignment,
    execute_start_game,
    execute_submit_pattern,
    execute_submit_prompt,
)
from lobby_realtime import GameNotifications
from pattern_store import InMemoryChainRepository
from player_http import handle_get_lobby_http, handle_join_http, handle_ready_http
from prompt_moderation import ModerationDecision
from room_store import handle_create_room_http


@dataclass(frozen=True)
class LoadTestConfig:
    rooms: int = 3
    players_per_room: int = 3
    relay_circles: int = 1
    game_mode: str = "player_created"
    max_workers: int = 8

    def __post_init__(self) -> None:
        if self.rooms < 1:
            raise ValueError("rooms must be >= 1")
        if not MIN_PLAYERS <= self.players_per_room <= MAX_PLAYERS:
            raise ValueError(f"players_per_room must be between {MIN_PLAYERS} and {MAX_PLAYERS}")
        if self.relay_circles not in allowed_relay_circles(self.players_per_room):
            raise ValueError(
                f"relay_circles={self.relay_circles} is invalid for {self.players_per_room} players"
            )
        if self.game_mode not in ("player_created", "ai_secret"):
            raise ValueError("game_mode must be 'player_created' or 'ai_secret'")
        if self.max_workers < 1:
            raise ValueError("max_workers must be >= 1")


@dataclass(frozen=True)
class RequestSample:
    endpoint: str
    status_code: int
    latency_ms: float
    ok: bool


@dataclass(frozen=True)
class LoadTestReport:
    rooms: int
    players_per_room: int
    simulated_players: int
    total_requests: int
    successful_requests: int
    failed_requests: int
    error_rate: float
    duration_seconds: float
    throughput_rps: float
    avg_latency_ms: float
    p95_latency_ms: float
    completed_rooms: int
    endpoint_stats: dict[str, dict[str, float | int]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_percentile(values: list[float], percentile: float) -> float:
    """Compute linear-interpolated percentile in [0, 100]; returns 0.0 if empty."""
    if not 0.0 <= percentile <= 100.0:
        raise ValueError("percentile must be between 0 and 100")
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (percentile / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return float(ordered[low])
    fraction = rank - low
    return float(ordered[low] + (ordered[high] - ordered[low]) * fraction)


def summarize_samples(
    samples: list[RequestSample],
    *,
    rooms: int,
    players_per_room: int,
    completed_rooms: int,
    duration_seconds: float,
) -> LoadTestReport:
    total_requests = len(samples)
    successful_requests = sum(1 for sample in samples if sample.ok)
    failed_requests = total_requests - successful_requests
    error_rate = (failed_requests / total_requests) if total_requests > 0 else 0.0
    throughput_rps = (total_requests / duration_seconds) if duration_seconds > 0 else 0.0

    latencies = [sample.latency_ms for sample in samples]
    avg_latency_ms = (sum(latencies) / total_requests) if total_requests > 0 else 0.0
    p95_latency_ms = compute_percentile(latencies, 95.0)

    by_endpoint: dict[str, list[RequestSample]] = defaultdict(list)
    for sample in samples:
        by_endpoint[sample.endpoint].append(sample)

    endpoint_stats: dict[str, dict[str, float | int]] = {}
    for endpoint, group in sorted(by_endpoint.items()):
        group_latencies = [s.latency_ms for s in group]
        endpoint_stats[endpoint] = {
            "count": len(group),
            "errors": sum(1 for s in group if not s.ok),
            "avg_ms": sum(group_latencies) / len(group),
            "p95_ms": compute_percentile(group_latencies, 95.0),
        }

    return LoadTestReport(
        rooms=rooms,
        players_per_room=players_per_room,
        simulated_players=rooms * players_per_room,
        total_requests=total_requests,
        successful_requests=successful_requests,
        failed_requests=failed_requests,
        error_rate=error_rate,
        duration_seconds=duration_seconds,
        throughput_rps=throughput_rps,
        avg_latency_ms=avg_latency_ms,
        p95_latency_ms=p95_latency_ms,
        completed_rooms=completed_rooms,
        endpoint_stats=endpoint_stats,
    )


class HttpTransport(Protocol):
    def request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any] | None]: ...


class AzureHttpTransport:
    """Real HTTP transport for load testing a deployed Azure Functions endpoint."""

    def __init__(self, base_url: str, timeout_seconds: float = 15.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds

    def request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any] | None]:
        url = f"{self._base_url}{path}"
        req_headers = {"Accept": "application/json", **(headers or {})}
        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            req_headers["Content-Type"] = "application/json"

        req = Request(url, data=data, headers=req_headers, method=method)
        try:
            with urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else None)
        except HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                body = json.loads(raw) if raw else None
            except ValueError:
                body = {"detail": raw}
            return exc.code, body
        except URLError as exc:
            return 0, {"detail": str(exc.reason)}


class InProcessFunctionTransport:
    """Thread-safe in-process transport routing /api/sessions requests to Azure Function handlers."""

    def __init__(
        self,
        room_repo: InMemoryRoomRepository,
        chain_repo: InMemoryChainRepository,
    ) -> None:
        self._room_repo = room_repo
        self._chain_repo = chain_repo

    def request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any] | None]:
        body_bytes = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
        clean_path = path.split("?", 1)[0]

        def make_req(route_params: dict[str, str] | None = None) -> func.HttpRequest:
            return func.HttpRequest(
                method=method,
                url=clean_path,
                headers=headers or {},
                route_params=route_params or {},
                body=body_bytes,
            )

        if method == "POST" and clean_path == "/api/sessions":
            resp = handle_create_room_http(make_req(), lambda: self._room_repo)
        elif match := re.fullmatch(r"/api/sessions/([A-Za-z0-9]+)/players", clean_path):
            code = match.group(1).upper()
            resp = handle_join_http(make_req({"session_code": code}), self._room_repo, code)
        elif match := re.fullmatch(r"/api/sessions/([A-Za-z0-9]+)/players/me/ready", clean_path):
            code = match.group(1).upper()
            resp = handle_ready_http(make_req({"session_code": code}), self._room_repo, code)
        elif match := re.fullmatch(r"/api/sessions/([A-Za-z0-9]+)", clean_path):
            code = match.group(1).upper()
            resp = handle_get_lobby_http(make_req({"session_code": code}), self._room_repo, code)
        elif match := re.fullmatch(r"/api/sessions/([A-Za-z0-9]+)/start", clean_path):
            code = match.group(1).upper()
            resp = execute_start_game(
                req=make_req({"session_code": code}),
                session_code=code,
                signalr_out=GameNotifications(),
                room_repo=self._room_repo,
                chain_repo=self._chain_repo,
                secret_challenge_generator=default_secret_challenge_generator,
            )
        elif match := re.fullmatch(r"/api/sessions/([A-Za-z0-9]+)/prompts", clean_path):
            code = match.group(1).upper()
            resp = execute_submit_prompt(
                req=make_req({"session_code": code}),
                session_code=code,
                signalr_out=GameNotifications(),
                room_repo=self._room_repo,
                chain_repo=self._chain_repo,
            )
        elif match := re.fullmatch(r"/api/sessions/([A-Za-z0-9]+)/assignment", clean_path):
            code = match.group(1).upper()
            resp = execute_get_assignment(
                req=make_req({"session_code": code}),
                session_code=code,
                room_repo=self._room_repo,
                chain_repo=self._chain_repo,
            )
        elif match := re.fullmatch(r"/api/sessions/([A-Za-z0-9]+)/submissions", clean_path):
            code = match.group(1).upper()
            resp = execute_submit_pattern(
                req=make_req({"session_code": code}),
                session_code=code,
                signalr_out=GameNotifications(),
                room_repo=self._room_repo,
                chain_repo=self._chain_repo,
            )
        else:
            return 404, {"code": "not_found", "detail": f"Unsupported path {clean_path}"}

        raw = resp.get_body().decode("utf-8") if resp.get_body() else ""
        parsed = json.loads(raw) if raw else None
        return resp.status_code, parsed


def _sample_pattern(tempo: int = 120) -> dict[str, Any]:
    steps = [i % 4 == 0 for i in range(16)]
    return {
        "schema_version": "1.0",
        "tempo": tempo,
        "step_count": 16,
        "tracks": [{"instrument": "kick", "steps": steps}],
    }


def _simulate_room(
    room_index: int,
    config: LoadTestConfig,
    transport: HttpTransport,
) -> tuple[bool, list[RequestSample]]:
    samples: list[RequestSample] = []

    def call(
        endpoint_label: str,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        expected_status: tuple[int, ...] = (200,),
    ) -> tuple[int, dict[str, Any] | None]:
        t0 = time.perf_counter()
        status, body = transport.request(method, path, headers=headers, json_body=json_body)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        samples.append(
            RequestSample(
                endpoint=endpoint_label,
                status_code=status,
                latency_ms=elapsed_ms,
                ok=status in expected_status,
            )
        )
        return status, body

    status, created = call(
        "POST /sessions",
        "POST",
        "/api/sessions",
        json_body={"player_name": f"Host_{room_index}", "max_players": config.players_per_room},
        expected_status=(201,),
    )
    if status != 201 or not created:
        return False, samples

    code = created["session_code"]
    players = [{"player_id": created["player_id"], "token": created["player_token"]}]

    for idx in range(2, config.players_per_room + 1):
        status, joined = call(
            "POST /sessions/{code}/players",
            "POST",
            f"/api/sessions/{code}/players",
            json_body={"player_name": f"P{room_index}_{idx}"},
            expected_status=(201,),
        )
        if status != 201 or not joined:
            return False, samples
        players.append({"player_id": joined["player_id"], "token": joined["player_token"]})

    latest_state: dict[str, Any] | None = None
    for player in players:
        status, latest_state = call(
            "PUT /sessions/{code}/players/me/ready",
            "PUT",
            f"/api/sessions/{code}/players/me/ready",
            headers={"X-Player-Token": player["token"]},
            json_body={"is_ready": True},
        )
        if status != 200 or not latest_state:
            return False, samples

    start_body: dict[str, Any] = {
        "expected_state_version": latest_state["state_version"],
        "relay_circles": config.relay_circles,
        "game_mode": config.game_mode,
    }
    status, started = call(
        "POST /sessions/{code}/start",
        "POST",
        f"/api/sessions/{code}/start",
        headers={"X-Player-Token": players[0]["token"]},
        json_body=start_body,
    )
    if status != 200 or not started:
        return False, samples

    if config.game_mode == "player_created":
        for idx, player in enumerate(players):
            status, started = call(
                "POST /sessions/{code}/prompts",
                "POST",
                f"/api/sessions/{code}/prompts",
                headers={"X-Player-Token": player["token"]},
                json_body={"prompt": f"Load test prompt {room_index}-{idx}"},
            )
            if status != 200 or not started:
                return False, samples

    total_rounds = int(started["total_rounds"])
    for round_num in range(1, total_rounds + 1):
        for player in players:
            status, assign_body = call(
                "GET /sessions/{code}/assignment",
                "GET",
                f"/api/sessions/{code}/assignment",
                headers={"X-Player-Token": player["token"]},
            )
            if status != 200 or not assign_body:
                return False, samples

            chain_id = assign_body["assignment"]["chain_id"]
            status, _ = call(
                "POST /sessions/{code}/submissions",
                "POST",
                f"/api/sessions/{code}/submissions",
                headers={"X-Player-Token": player["token"]},
                json_body={
                    "chain_id": chain_id,
                    "expected_round": round_num,
                    "submission_id": f"{code}-r{round_num}-{player['player_id']}-{uuid4().hex[:8]}",
                    "pattern": _sample_pattern(110 + round_num),
                },
            )
            if status != 200:
                return False, samples

    status, final_state = call(
        "GET /sessions/{code}",
        "GET",
        f"/api/sessions/{code}",
        headers={"X-Player-Token": players[0]["token"]},
    )
    if status != 200 or not final_state:
        return False, samples

    return final_state.get("status") == "listening", samples


def offline_prompt_check() -> Any:
    """Accept every prompt, so an in-process run needs no AI service."""
    decision = ModerationDecision(allowed=True, category="allowed", explanation="Local dry run.")
    return patch("gameplay_service.moderate_prompt", return_value=decision)


def run_load_test(
    config: LoadTestConfig,
    transport_factory: Callable[[], HttpTransport],
) -> LoadTestReport:
    """Run concurrent simulated rooms and aggregate performance metrics."""
    all_samples: list[RequestSample] = []
    completed_rooms = 0
    started_at = time.perf_counter()

    with ThreadPoolExecutor(max_workers=config.max_workers) as executor:
        futures = [
            executor.submit(_simulate_room, idx, config, transport_factory())
            for idx in range(config.rooms)
        ]
        for future in as_completed(futures):
            completed, samples = future.result()
            all_samples.extend(samples)
            if completed:
                completed_rooms += 1

    duration_seconds = time.perf_counter() - started_at
    return summarize_samples(
        all_samples,
        rooms=config.rooms,
        players_per_room=config.players_per_room,
        completed_rooms=completed_rooms,
        duration_seconds=duration_seconds,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="ChaosComposer multi-room load tester")
    parser.add_argument("--base-url", help="Deployed Azure Functions base URL (e.g. https://app.azurewebsites.net)")
    parser.add_argument("--in-process", action="store_true", help="Run against in-process handlers for local dry-run")
    parser.add_argument("--rooms", type=int, default=4)
    parser.add_argument("--players", type=int, default=3)
    parser.add_argument("--circles", type=int, default=1)
    parser.add_argument("--mode", choices=["player_created", "ai_secret"], default="player_created")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--output", help="Optional path to write JSON report")
    args = parser.parse_args()

    config = LoadTestConfig(
        rooms=args.rooms,
        players_per_room=args.players,
        relay_circles=args.circles,
        game_mode=args.mode,
        max_workers=args.workers,
    )

    if args.in_process or not args.base_url:
        room_repo = InMemoryRoomRepository()
        chain_repo = InMemoryChainRepository()
        factory: Callable[[], HttpTransport] = lambda: InProcessFunctionTransport(room_repo, chain_repo)
        with offline_prompt_check():
            report = run_load_test(config, factory)
    else:
        base_url = args.base_url
        factory = lambda: AzureHttpTransport(base_url)
        report = run_load_test(config, factory)

    rendered = json.dumps(report.to_dict(), indent=2)
    print(rendered)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(rendered + "\n")


if __name__ == "__main__":
    main()
