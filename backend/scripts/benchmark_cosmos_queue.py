"""Lightweight live Cosmos DB RU and latency benchmark for Phase 3."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from azure.core import MatchConditions
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from pattern_store import get_chain_repository  


def load_local_cosmos_settings(path: Path) -> None:
    """Load only COSMOS_* and AZURE_CLIENT_ID from local.settings.json without printing them."""
    if not path.is_file():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    for key, value in data.get("Values", {}).items():
        if (key.startswith("COSMOS_") or key == "AZURE_CLIENT_ID") and key not in os.environ and value:
            os.environ[key] = str(value)


def last_ru(container: Any) -> float:
    try:
        headers = container.client_connection.last_response_headers
        return float(headers.get("x-ms-request-charge", 0.0)) if headers else 0.0
    except (AttributeError, TypeError, ValueError):
        return 0.0


def run_query(
    container: Any,
    query: str,
    parameters: list[dict[str, Any]],
    *,
    partition_key: str | None = None,
) -> tuple[list[dict[str, Any]], float]:
    kwargs: dict[str, Any] = {"query": query, "parameters": parameters}
    if partition_key is not None:
        kwargs["partition_key"] = partition_key
    else:
        kwargs["enable_cross_partition_query"] = True

    items: list[dict[str, Any]] = []
    total_ru = 0.0
    for page in container.query_items(**kwargs).by_page():
        items.extend(list(page))
        total_ru += last_ru(container)
    return items, total_ru


def summarise(samples: list[tuple[float, float]]) -> dict[str, Any]:
    latencies = sorted(ms for ms, _ in samples)
    rus = [ru for _, ru in samples]
    p95_idx = max(0, min(len(latencies) - 1, int(round(0.95 * (len(latencies) - 1)))))
    return {
        "n": len(samples),
        "mean_ms": round(statistics.mean(latencies), 2),
        "p50_ms": round(statistics.median(latencies), 2),
        "p95_ms": round(latencies[p95_idx], 2),
        "max_ms": round(latencies[-1], 2),
        "mean_ru": round(statistics.mean(rus), 2),
        "max_ru": round(max(rus), 2),
        "total_ru": round(sum(rus), 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark Cosmos DB RU and latency for ChaosComposer.")
    parser.add_argument("--iterations", type=int, default=10, help="Samples per operation (default: 10).")
    parser.add_argument("--local-settings", default=str(BACKEND_DIR / "local.settings.json"))
    parser.add_argument(
        "--output",
        default=str(BACKEND_DIR / "evaluation" / "e4_cosmos_benchmark.json"),
    )
    args = parser.parse_args()

    load_local_cosmos_settings(Path(args.local_settings))
    container = get_chain_repository().container_client

    room_id = f"BENCH-E4-{uuid4().hex[:6].upper()}"
    now_iso = datetime.now(timezone.utc).isoformat()
    match_id = f"{room_id}:g1"
    job_id = f"aijob:{match_id}:c1:guess_evaluation"
    results: dict[str, list[tuple[float, float]]] = {}
    errors: dict[str, str] = {}

    def record(name: str, ms: float, ru: float) -> None:
        results.setdefault(name, []).append((ms, ru))

    try:
        room_doc = {
            "id": "room",
            "roomId": room_id,
            "type": "room",
            "state": {"status": "finished", "state_version": 1},
            "players": [{"player_id": f"p{i}", "name": f"Bench{i}"} for i in range(1, 5)],
            "benchmark": True,
        }
        t0 = time.perf_counter()
        container.create_item(body=room_doc)
        record("create_room", (time.perf_counter() - t0) * 1000, last_ru(container))

        sample_tracks = [
            {"instrument": inst, "steps": [i % 4 == 0 for i in range(16)], "notes": []}
            for inst in ("kick", "snare", "hihat", "bass")
        ]
        for idx in range(1, 5):
            chain_doc = {
                "id": f"c{idx}",
                "roomId": room_id,
                "type": "chain",
                "original_prompt": f"benchmark prompt {idx}",
                "versions": [
                    {
                        "version_id": f"v{r}",
                        "round": r,
                        "player_id": f"p{r}",
                        "player_name": f"Bench{r}",
                        "pattern": {"version": "2.0", "tempo": 120, "tracks": sample_tracks},
                    }
                    for r in range(1, 5)
                ],
                "benchmark": True,
            }
            t0 = time.perf_counter()
            container.create_item(body=chain_doc)
            record("create_chain_4_versions", (time.perf_counter() - t0) * 1000, last_ru(container))

        for idx in range(1, 5):
            jid = f"aijob:{match_id}:c{idx}:guess_evaluation"
            jdoc = {
                "id": jid,
                "roomId": room_id,
                "type": "ai_job",
                "job_type": "guess_evaluation",
                "match_id": match_id,
                "chain_id": f"c{idx}",
                "status": "completed",
                "attempt_count": 1,
                "payload": {},
                "result": {"scoring_version": "guess-v2", "results": []},
                "error_code": None,
                "error_detail": None,
                "retryable": False,
                "created_at": now_iso,
                "updated_at": now_iso,
                "queued_at": now_iso,
                "completed_at": now_iso,
                "benchmark": True,
            }
            t0 = time.perf_counter()
            container.create_item(body=jdoc)
            record("create_ai_job", (time.perf_counter() - t0) * 1000, last_ru(container))

        for _ in range(args.iterations):
            t0 = time.perf_counter()
            container.read_item(item="room", partition_key=room_id)
            record("point_read_room", (time.perf_counter() - t0) * 1000, last_ru(container))

            t0 = time.perf_counter()
            container.read_item(item=job_id, partition_key=room_id)
            record("point_read_ai_job", (time.perf_counter() - t0) * 1000, last_ru(container))

        for _ in range(args.iterations):
            t0 = time.perf_counter()
            _, ru = run_query(
                container,
                "SELECT * FROM c WHERE c.roomId = @r AND c.type = 'chain'",
                [{"name": "@r", "value": room_id}],
                partition_key=room_id,
            )
            record("query_partition_chains_full", (time.perf_counter() - t0) * 1000, ru)

            t0 = time.perf_counter()
            _, ru = run_query(
                container,
                "SELECT * FROM c WHERE c.roomId = @r AND c.type = 'ai_job'",
                [{"name": "@r", "value": room_id}],
                partition_key=room_id,
            )
            record("query_partition_jobs_full", (time.perf_counter() - t0) * 1000, ru)

            t0 = time.perf_counter()
            _, ru = run_query(
                container,
                "SELECT c.id, c.status, c.chain_id, c.updated_at FROM c WHERE c.roomId = @r AND c.type = 'ai_job'",
                [{"name": "@r", "value": room_id}],
                partition_key=room_id,
            )
            record("query_partition_jobs_projected", (time.perf_counter() - t0) * 1000, ru)

        try:
            for _ in range(args.iterations):
                t0 = time.perf_counter()
                _, ru = run_query(
                    container,
                    (
                        "SELECT TOP @limit * FROM c "
                        "WHERE c.type = 'ai_job' AND c.status = 'pending' "
                        "AND (NOT IS_DEFINED(c.queued_at) OR IS_NULL(c.queued_at)) "
                        "AND c.created_at <= @cutoff "
                        "ORDER BY c.created_at ASC"
                    ),
                    [
                        {"name": "@limit", "value": 25},
                        {"name": "@cutoff", "value": "1970-01-01T00:00:00+00:00"},
                    ],
                )
                record("query_cross_partition_outbox", (time.perf_counter() - t0) * 1000, ru)
        except CosmosHttpResponseError as exc:
            errors["query_cross_partition_outbox"] = f"{exc.status_code}: {exc.sub_status}"

        current = container.read_item(item=job_id, partition_key=room_id)
        stale_etag = current["_etag"]
        for i in range(args.iterations):
            current["attempt_count"] = i + 2
            t0 = time.perf_counter()
            current = container.replace_item(
                item=job_id,
                body=current,
                etag=current["_etag"],
                match_condition=MatchConditions.IfNotModified,
                retry_write=0,
            )
            record("replace_ai_job_etag", (time.perf_counter() - t0) * 1000, last_ru(container))

        for _ in range(3):
            t0 = time.perf_counter()
            try:
                container.replace_item(
                    item=job_id,
                    body=current,
                    etag=stale_etag,
                    match_condition=MatchConditions.IfNotModified,
                    retry_write=0,
                )
            except CosmosAccessConditionFailedError:
                record("replace_ai_job_etag_412", (time.perf_counter() - t0) * 1000, last_ru(container))

            t0 = time.perf_counter()
            try:
                container.create_item(body={k: v for k, v in current.items() if not k.startswith("_")})
            except CosmosResourceExistsError:
                record("create_ai_job_dedup_409", (time.perf_counter() - t0) * 1000, last_ru(container))

    finally:
        try:
            docs, _ = run_query(
                container,
                "SELECT c.id FROM c WHERE c.roomId = @r",
                [{"name": "@r", "value": room_id}],
                partition_key=room_id,
            )
            for doc in docs:
                try:
                    container.delete_item(item=doc["id"], partition_key=room_id)
                except CosmosResourceNotFoundError:
                    pass
        except Exception as exc:
            errors["cleanup"] = f"{type(exc).__name__}: {exc}"

    report = {
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "database": os.environ.get("COSMOS_DATABASE_NAME", ""),
        "container": os.environ.get("COSMOS_CHAINS_CONTAINER", ""),
        "synthetic_room_id": room_id,
        "iterations": args.iterations,
        "operations": {name: summarise(samples) for name, samples in results.items()},
        "errors": errors,
    }
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"{'Operation':34} {'n':>3} {'mean ms':>9} {'p95 ms':>9} {'mean RU':>9} {'max RU':>9}")
    print("-" * 78)
    for name, s in report["operations"].items():
        print(f"{name:34} {s['n']:3d} {s['mean_ms']:9.2f} {s['p95_ms']:9.2f} {s['mean_ru']:9.2f} {s['max_ru']:9.2f}")
    if errors:
        print("\nErrors:", errors)
    print(f"\nSaved to {out_path}")


if __name__ == "__main__":
    main()