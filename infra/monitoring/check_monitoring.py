"""Check the monitoring queries and metrics against Azure. Read-only; needs `az login`.

python infra/monitoring/check_monitoring.py [--timespan P7D]

1. Runs every query in queries/ and optional-paid-log-alerts/ against the real Application Insights data.
2. Runs the parsing and alert logic on synthetic rows, using the real query engine.
   Nothing is written to Azure.
3. Confirms that every platform metric in the workbook and alert rules exists.
4. Counts the alert rules in the subscription against the free metric time series.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from time import sleep

from build_workbook import OUTPUT, RESOURCES, ROOT

AZ = shutil.which("az")
API = "https://api.loganalytics.io"
SAMPLES = (ROOT / "telemetry_samples.txt").read_text(encoding="utf-8").splitlines() + [
    # Proposed contract for the queue feature; no code emits it yet.
    "queue_job job_type=evaluation job_id=9cef687e-09dc-471e-bfd8-cf70e5dfcf23 outcome=succeeded "
    "attempt=2 queue_ms=1200 duration_ms=2500",
]
# Redacted Cosmos DB records, produced by the real SDK in backend/tests/test_log_redaction.py.
COSMOS_SAMPLES = json.loads((ROOT / "cosmos_log_samples.json").read_text(encoding="utf-8"))
FREE_METRIC_SERIES = 10


def az(*args: str) -> str:
    result = subprocess.run([AZ, *args], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f"az {args[0]} {args[1]} failed: {result.stderr.strip()[-400:]}")
    return result.stdout.strip()


def run_query(token: str, resource_id: str, query: str, timespan: str) -> list[dict]:
    request = urllib.request.Request(
        f"{API}/v1{resource_id}/query", json.dumps({"query": query, "timespan": timespan}).encode(),
        {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            body = json.load(response)
    except urllib.error.HTTPError as exc:
        raise ValueError(exc.read().decode()[:600]) from None
    if "error" in body:
        raise ValueError(json.dumps(body["error"])[:600])
    table = body["tables"][0]
    names = [column["name"] for column in table["columns"]]
    return [dict(zip(names, row)) for row in table["rows"]]


def synthetic_traces(lines: list[str] = SAMPLES) -> str:
    rows = ",\n".join(f'datetime(2026-12-26), {json.dumps(line)}, "op1", "sample", 1' for line in lines)
    return ("let traces = datatable(timestamp:datetime, message:string, operation_Id:string, "
            f"operation_Name:string, itemCount:int)[\n{rows}];\n")


def synthetic_requests(count: int, errors: int = 0, duration: int = 100, name: str = "get_session") -> str:
    return (
        f"let requests = range i from 1 to {max(count, 1)} step 1 | where i <= {count} | project timestamp = now(), name = '{name}', "
        f"resultCode = iff(i <= {errors}, '503', '200'), success = true, duration = real({duration}), itemCount = 1, "
        "operation_Id = tostring(i), customDimensions = dynamic({'HttpMethod': 'GET'});\n"
    )


def synthetic_ai(count: int, failures: int, feature: str = "prompt_suggestions") -> str:
    return (
        f"let traces = range i from 1 to {max(count, 1)} step 1 | where i <= {count} | project timestamp = now(), operation_Id = tostring(i), "
        f"itemCount = 1, message = strcat('ai_request operation=generate_text feature={feature} attempts=1 "
        f"duration_ms=900 outcome=', iff(i <= {failures}, 'timeout', 'success'));\n"
    )


def query_text(path: str) -> str:
    return (ROOT / f"{path}.kql").read_text(encoding="utf-8")


def contract_checks() -> list[tuple[str, str, object]]:
    """(name, query, predicate over the returned rows)"""
    traces, ai = synthetic_traces(), lambda n: query_text(f"queries/{n}")
    cosmos = synthetic_traces(COSMOS_SAMPLES)
    one_request = synthetic_requests(1).replace("tostring(i)", "'op1'")

    def alert(name: str, fires: bool, *setup: str):
        label = f"alert {name} {'fires' if fires else 'stays quiet'}"
        return label, "".join(setup) + query_text(f"optional-paid-log-alerts/{name}"), lambda rows: bool(rows) is fires

    return [
        ("ai_summary parses requests", traces + ai("ai_summary"), lambda rows: {
            (r["Feature"], r["Requests"], r["Failed"], r["Retries"], r["TotalTokens"]) for r in rows
        } == {("prompt_suggestions", 1, 0, 0, 16), ("unspecified", 1, 1, 1, 0)}),
        ("ai_reliability parses events", traces + ai("ai_reliability"), lambda rows: {
            (r["Event"], r["Reason"]) for r in rows
        } == {("ai_request", "timeout"), ("ai_retry", "rate_limited"), ("ai_rate_limit", "rate_limited"),
              ("ai_initialization", "configuration")}),
        ("ai_fallbacks parses fallbacks", traces + ai("ai_fallbacks"), lambda rows: [
            (r["Feature"], r["Reason"], r["Fallbacks"]) for r in rows] == [("secret_challenges", "timeout", 1)]),
        ("queue_jobs parses proposed contract", traces + ai("queue_jobs"), lambda rows: [
            (r["JobType"], r["Outcome"], r["Retries"], r["P95WaitMs"]) for r in rows
        ] == [("evaluation", "succeeded", 1, 1200)]),
        ("cosmos_by_function works after redaction", cosmos + ai("cosmos_by_function"), lambda rows: [
            (r["Function"], r["Calls"], r["RequestUnits"], r["P95ServerMs"]) for r in rows
        ] == [("sample", 2, 1.4, 21.3)]),
        ("cosmos_errors works after redaction", cosmos + ai("cosmos_errors"), lambda rows: [
            (r["Status"], r["Meaning"], r["Calls"]) for r in rows] == [(429, "Throttled", 1)]),
        ("operation_trace works after redaction",
         cosmos + one_request + ai("operation_trace").replace('operation = ""', 'operation = "op1"'),
         lambda rows: {(r["Kind"], r["Detail"]) for r in rows} == {
             ("request", "get_session returned 200"), ("http out", "GET example.documents.azure.com"),
             ("http in", "status 200, 1.05 RU"), ("http in", "status 429, 0.38 RU")}),
        alert("api_server_errors", True, synthetic_requests(100, errors=5)),
        alert("api_server_errors", False, synthetic_requests(100, errors=4)),
        alert("api_server_errors", False, synthetic_requests(200, errors=5)),
        alert("api_server_errors", False, synthetic_requests(10, errors=10, name="ai_readiness")),
        alert("api_latency", True, synthetic_requests(20, duration=2500), synthetic_ai(0, 0)),
        alert("api_latency", False, synthetic_requests(19, duration=2500), synthetic_ai(0, 0)),
        alert("api_latency", False, synthetic_requests(20, duration=2500), synthetic_ai(20, 0)),
        alert("game_timer_stopped", True, synthetic_requests(29, name="process_expired_games")),
        alert("game_timer_stopped", True, synthetic_requests(0)),
        alert("game_timer_stopped", False, synthetic_requests(60, name="process_expired_games")),
        alert("ai_failures", True, synthetic_ai(10, 3)),
        alert("ai_failures", False, synthetic_ai(100, 3)),
        alert("ai_failures", False, synthetic_ai(5, 5, feature="smoke_check")),
    ]


def used_metrics() -> set[tuple[str, str]]:
    metrics = set()
    for item in json.loads(OUTPUT.read_text(encoding="utf-8"))["items"]:
        if item["type"] == 10:
            for entry in item["content"]["metrics"]:
                metrics.add((entry["namespace"], entry["metric"].rsplit("-", 1)[1]))
    alerts = (ROOT / "free-alerts.bicep").read_text(encoding="utf-8")
    for namespace, name in re.findall(r"namespace: '([^']+)'\s+metric: '([^']+)'", alerts):
        metrics.add((namespace.lower(), name))
    return metrics


def monitored_series(rule: dict) -> int:
    """Time series in one metric alert rule. Wildcards and exclusions are unbounded."""
    properties, total = rule["properties"], 0
    for criterion in properties["criteria"].get("allOf", []):
        series = len(properties["scopes"])
        for dimension in criterion.get("dimensions") or []:
            if dimension["operator"] != "Include" or "*" in dimension["values"]:
                return 10_000
            series *= len(dimension["values"])
        total += series
    return total


def alert_rules(kind: str, version: str) -> list[dict]:
    subscription = az("account", "show", "--query", "id", "-o", "tsv")
    url = f"https://management.azure.com/subscriptions/{subscription}/providers/Microsoft.Insights/{kind}"
    return json.loads(az("rest", "--method", "get", "--url", f"{url}?api-version={version}", "-o", "json"))["value"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--resource-group", default="rg-groupt-chaoscomposer-dev")
    parser.add_argument("--timespan", default="P7D", help="ISO 8601 duration for the real queries")
    args = parser.parse_args()

    resources = json.loads(az("resource", "list", "-g", args.resource_group, "-o", "json"))
    ids = {r["type"].lower(): r["id"] for r in resources if r["type"].lower() in RESOURCES.values()}
    app_insights = ids["microsoft.insights/components"]
    token = az("account", "get-access-token", "--resource", API, "--query", "accessToken", "-o", "tsv")
    failures = 0

    def report(section: str, name: str, status: str) -> None:
        nonlocal failures
        failures += status.startswith("FAIL")
        print(f"{section:9} {name:52} {status}")

    def attempt(query: str, timespan: str):
        try:
            return run_query(token, app_insights, query, timespan)
        except ValueError as exc:
            return exc
        except OSError:  # A dropped connection says nothing about the query, so try once more.
            sleep(3)
            try:
                return run_query(token, app_insights, query, timespan)
            except (ValueError, OSError) as exc:
                return exc

    paths = sorted(ROOT.glob("queries/*.kql")) + sorted(ROOT.glob("optional-paid-log-alerts/*.kql"))
    checks = contract_checks()
    with ThreadPoolExecutor(max_workers=4) as pool:
        live = pool.map(lambda path: attempt(path.read_text(encoding="utf-8"), args.timespan), paths)
        for path, rows in zip(paths, live):
            failed = isinstance(rows, Exception)
            status = f"FAIL {rows}" if failed else f"{len(rows)} rows" if rows else "empty"
            report("live", f"{path.parent.name}/{path.stem}", status)
        results = pool.map(lambda check: attempt(check[1], "P1D"), checks)
        for (name, _, accept), rows in zip(checks, results):
            passed = not isinstance(rows, Exception) and accept(rows)
            report("synthetic", name, "ok" if passed else f"FAIL {rows}")
        metrics = used_metrics()
        types = sorted({namespace for namespace, _ in metrics})
        definitions = dict(zip(types, pool.map(lambda kind: set(json.loads(az(
            "monitor", "metrics", "list-definitions", "--resource", ids[kind], "--query", "[].name.value", "-o", "json",
        ))), types)))
        for namespace, name in sorted(metrics):
            report("metric", f"{namespace}/{name}", "exists" if name in definitions[namespace] else "FAIL not defined")

    series = sum(monitored_series(rule) for rule in alert_rules("metricAlerts", "2018-03-01"))
    over = "FAIL " if series > FREE_METRIC_SERIES else ""
    report("alerts", "metric time series in subscription", f"{over}{series} of {FREE_METRIC_SERIES} free")
    report("alerts", "activity log rules (free)", str(len(alert_rules("activityLogAlerts", "2020-10-01"))))
    report("alerts", "log search rules (paid)", str(len(alert_rules("scheduledQueryRules", "2023-12-01"))))

    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
