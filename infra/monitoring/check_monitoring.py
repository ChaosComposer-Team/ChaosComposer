"""Check the monitoring queries and metrics against Azure. Read-only; needs `az login`.

python infra/monitoring/check_monitoring.py [--timespan P7D]

1. Runs every query in queries/ and optional-paid-log-alerts/ against the real Application Insights data.
2. Runs the parsing and alert logic on synthetic rows, using the real query engine.
   Nothing is written to Azure.
3. Confirms that every platform metric in the workbook and alert rules exists.
4. Sends the billing requests of the Cost & Usage tab. They need access to the subscription's billing.
   Without it they are reported as "no access", which is not a failure.
5. Counts the alert rules in the subscription against the free metric time series.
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
from datetime import datetime, timedelta, timezone
from time import sleep

from build_workbook import OUTPUT, RESOURCES, ROOT, read_query

AZ = shutil.which("az")
API = "https://api.loganalytics.io"
SAMPLES = (ROOT / "telemetry_samples.txt").read_text(encoding="utf-8").splitlines() + [
    "queue_job job_type=evaluation job_id=9cef687e-09dc-471e-bfd8-cf70e5dfcf23 outcome=succeeded "
    "attempt=2 queue_ms=1200 duration_ms=2500 game=none",
]
# Redacted Cosmos DB records, produced by the real SDK in backend/tests/test_log_redaction.py.
COSMOS_SAMPLES = json.loads((ROOT / "cosmos_log_samples.json").read_text(encoding="utf-8"))
FREE_METRIC_SERIES = 10


def az(*args: str) -> str:
    if not AZ:
        raise SystemExit("Azure CLI ('az') was not found on PATH.")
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
    return read_query(ROOT / f"{path}.kql")


# --- Cost & Usage: a small made-up history with costs that can be checked by hand.

def cost_history() -> str:
    """One row per request: (minutes ago, function, path, status, operation), and the log lines it wrote."""
    room = "/api/sessions/{}/{}".format
    ai = "ai_request operation=generate_text deployment={} attempts=1 outcome=success prompt_tokens={} completion_tokens={} total_tokens=0 cached_tokens={}".format
    ru = "Response status: 200 'x-ms-request-charge': '{}'".format
    start = "game_event event=started game={} players={} mode={} bars=2 rounds=4".format
    end = "game_event event=ended game={} outcome={} duration_s={}".format
    history = [
        # AAAA: a completed game, then a cancelled one in the same room.
        (300, "create_session", "/api/sessions", 201, "a0", []),
        (299, "join_session", room("AAAA", "players"), 200, "a1", [ru(10)]),
        (298, "start_session", room("AAAA", "start"), 200, "a2", [start("g1", 4, "player_created")]),
        (290, "submit_prompt", room("AAAA", "prompts"), 200, "a3", [ai("chaoscomposer-gpt", 1000, 100, 200), ru(5)]),
        (289, "process_ai_evaluation_job", "", 0, "a4", [ai("chaoscomposer-embeddings", 1000, 0, "None"), "queue_job job_type=x job_id=a4 outcome=succeeded game=g1"]),
        (288, "process_expired_games", "", 0, "a5", [end("g1", "completed", 600), ru(100)]),
        (280, "start_session", room("aaaa", "start"), 200, "a6", [start("g2", 4, "ai_secret")]),
        (279, "end_session_game", room("AAAA", "end"), 200, "a7", [end("g2", "cancelled", 60)]),
        # BBBB: from before game tracking. Its queue job is only known by the job document's path.
        (270, "start_session", room("BBBB", "start"), 200, "b1", []),
        (265, "submit_prompt", room("BBBB", "prompts"), 200, "b2", []),
        (260, "process_ai_evaluation_job", "", 0, "b3", [ai("chaoscomposer-gpt", 500, 0, "None"), "queue_job job_type=x job_id=b3 outcome=succeeded",
                                                       "Request URL: 'https://x/docs/aijob%3ABBBB%3Ag1%3Ac'"]),
        (250, "submit_endgame", room("BBBB", "endgame/awards"), 200, "b4", []),
        # No ending: idle for hours, still being played, players left, and an old game without any evidence.
        (240, "start_session", room("CCCC", "start"), 200, "c1", [start("g3", 3, "ai_secret")]),
        (5, "start_session", room("DDDD", "start"), 200, "d1", [start("g4", 3, "ai_secret")]),
        (200, "start_session", room("EEEE", "start"), 200, "e1", [start("g5", 3, "ai_secret"), end("g5", "abandoned", 5)]),
        (230, "start_session", room("GGGG", "start"), 200, "g1", []),
        # Not part of a game: a room that never started, a refused start and a health check that uses AI.
        (220, "create_session", "/api/sessions", 201, "f0", []),
        (219, "start_session", room("FFFF", "start"), 422, "f1", [ru(1)]),
        (210, "ai_readiness", "/api/health/ai", 200, "h1", [ai("chaoscomposer-gpt", 100, 10, 0)]),
    ]
    requests = ",\n".join(f"{ago}, {json.dumps(name)}, {json.dumps(path and 'https://x' + path)}, '{status}', 500.0, '{op}'"
                          for ago, name, path, status, op, _ in history)
    traces = ",\n".join(f"{ago}, {json.dumps(line)}, '{op}'" for ago, _, _, _, op, lines in history for line in lines)
    size = "itemCount = 1, _BilledSize = 1000.0"
    empty = "".join(f"let {name} = datatable(timestamp:datetime, _BilledSize:real)[];\n" for name in ("exceptions", "customMetrics", "performanceCounters"))
    return (f"let requests = datatable(ago:long, name:string, url:string, resultCode:string, duration:real, operation_Id:string)[\n{requests}]\n"
            f"| extend timestamp = now() - ago * 1m, {size};\n"
            f"let traces = datatable(ago:long, message:string, operation_Id:string)[\n{traces}]\n| extend timestamp = now() - ago * 1m, {size};\n{empty}")


RUN = 2 * 3.7e-5 + 4e-7  # One second of a 2 GB instance, and one execution.
AI_COSTS = {"g1": 800 * 0.4e-6 + 200 * 0.1e-6 + 100 * 1.6e-6 + 1000 * 0.02e-6, "old": 500 * 0.4e-6, "check": 100 * 0.4e-6 + 10 * 1.6e-6}


def games_are_right(rows: list[dict]) -> bool:
    found = {(r["Status"], r["Mode"], r["Players"], r["AI requests"], r["AI ($)"], r["Total ($)"], r["Game"][:3]) for r in rows}
    return len(rows) == 7 and [r["Game"] for r in rows][0] == "g4" and found == {
        ("Completed", "player_created", 4, 2, round(AI_COSTS["g1"], 4), round(AI_COSTS["g1"] + 4 * RUN + 15 * 0.305e-6, 4), "g1"),
        ("Cancelled", "ai_secret", 4, 0, 0, round(2 * RUN, 4), "g2"),
        ("Completed", "player_created", None, 1, round(AI_COSTS["old"], 4), round(AI_COSTS["old"] + 4 * RUN, 4), "old"),
        ("Expired", "ai_secret", 3, 0, 0, round(RUN, 4), "g3"), ("In progress", "ai_secret", 3, 0, 0, round(RUN, 4), "g4"),
        ("Abandoned", "ai_secret", 3, 0, 0, round(RUN, 4), "g5"), ("Unknown", "unknown", None, 0, 0, round(RUN, 4), "old"),
    }


def summary_is_right(rows: list[dict]) -> bool:
    values = {r["Measure"]: r["Value"] for r in rows}
    return [values[name] for name in ("Rooms created", "Games started", "Games completed", "Completion rate")] == ["2", "7", "2", "40.0%"] and \
        "Of 5 games" in rows[3]["Basis"] and values["Average cost per player"] == f"${round((AI_COSTS['g1'] + 4 * RUN + 15 * 0.305e-6) / 4, 4)}"


def nothing_is_counted_twice(rows: list[dict]) -> bool:
    """Every run belongs to one game or to none, and both together are the whole."""
    services = {r["Service"]: r for r in rows}

    def total(name: str) -> float:
        return services[name]["Games ($)"] + services[name]["Not part of a game ($)"]
    return abs(total("Functions") - 19 * RUN) < 2e-4 and abs(total("Foundry Models") - sum(AI_COSTS.values())) < 2e-4 and \
        services["Functions"]["Estimated bill ($)"] == 0 and services["Azure Cosmos DB"]["Use"].startswith("116") and services["Storage"]["Games ($)"] is None


def credit(total: str, left: str, days: int) -> str:
    expiry = (datetime.now(timezone.utc) + timedelta(days=days, hours=1)).isoformat() if total else ""
    return query_text("queries/cost_credit").replace("CreditTotal", total).replace("CreditLeft", left).replace("CreditExpiry", expiry)


def billing_requests(subscription: str, group: str, hours: int = 24 * 30) -> list[tuple[str, str]]:
    """Send the workbook's own Azure Resource Manager requests and read them with its own column paths."""
    now = datetime.now(timezone.utc)
    values = {"__SUBSCRIPTION_ID__": subscription, "__RESOURCE_GROUP_ID__": group,
              "{CostRange:startISO}": (now - timedelta(hours=hours)).isoformat(), "{CostRange:endISO}": now.isoformat()}
    token, results = az("account", "get-access-token", "--query", "accessToken", "-o", "tsv"), []

    def pick(document, path: str):
        for name, index in re.findall(r"\.(\w+)|\[(\d+)\]", path):
            document = document[name] if name else document[int(index)]
        return document

    for item in json.loads(OUTPUT.read_text(encoding="utf-8"))["items"]:
        for part in [item["content"], *item["content"].get("parameters", [])]:
            if part.get("queryType") != 12:
                continue
            text, name = part["query"], part.get("name") or item["name"]
            for key, value in values.items():
                text = text.replace(key, value)
            request = json.loads(text)
            url = f"https://management.azure.com{request['path']}?" + "&".join(f"{p['key']}={p['value']}" for p in request["urlParams"])
            for wait in (15, 30, None):
                try:
                    with urllib.request.urlopen(urllib.request.Request(
                        url, request["data"].encode() if request["data"] else None,
                        {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, method=request["method"],
                    ), timeout=60) as response:
                        body = json.load(response)
                    settings = request["transformers"][0]["settings"]
                    rows = [{column["columnid"]: pick(row, column["path"]) for column in settings["columns"]}
                            for row in (pick(body, settings["tablePath"]) if settings["tablePath"] else [body])]
                    if item["name"] == "cost_parameters":
                        values[f"{{{name}}}"] = str(rows[0]["value"])
                    results.append((name, f"{len(rows)} row(s)"))
                except urllib.error.HTTPError as exc:
                    if exc.code == 429 and wait:
                        sleep(wait)
                        continue
                    results.append((name, "no access" if exc.code in (401, 403) else f"FAIL HTTP {exc.code}"))
                except (KeyError, IndexError, TypeError):
                    results.append((name, "FAIL the answer has another shape"))
                break
    return results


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
        ("queue_jobs parses job lines", traces + ai("queue_jobs"), lambda rows: [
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
        ("cost_games: status, mode, players and cost", cost_history() + ai("cost_games"), games_are_right),
        ("cost_games: filters", cost_history() + ai("cost_games").replace('status = "all"', 'status = "Completed"').replace(
            'mode = "all"', 'mode = "player_created"'), lambda rows: len(rows) == 2),
        ("cost_summary: rates and averages", cost_history() + ai("cost_summary"), summary_is_right),
        ("cost_summary without any telemetry", cost_history().replace("_BilledSize = 1000.0;", "_BilledSize = 1000.0 | take 0;") + ai("cost_summary"),
         lambda rows: [r["Value"] for r in rows if r["Measure"] in ("Games started", "Completion rate", "AI share of game cost")] == ["0", "No data", "No data"]),
        ("cost_services: nothing is counted twice", cost_history() + ai("cost_services"), nothing_is_counted_twice),
        ("cost_trend: one total per day", cost_history() + ai("cost_trend"), lambda rows: abs(sum(
            value for r in rows for name, value in r.items() if name != "timestamp") - 19 * RUN - sum(AI_COSTS.values()) - 116 * 0.305e-6) < 1e-7),
        *[(f"cost_credit shows {state}", credit(*values), lambda rows, state=state: rows[0]["Status"] == state) for state, values in (
            ("OK", ("100.0", "97.77", 300)), ("Low", ("100.0", "20", 300)), ("Low", ("100.0", "90", 45)), ("Critical", ("100.0", "9.9", 300)),
            ("Critical", ("100.0", "90", 10)), ("Not available", ("", "", 0)), ("Not available", ("<unset>", "<unset>", 0)))],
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
        live = pool.map(lambda path: attempt(read_query(path), args.timespan), paths)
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

    group = app_insights.split("/providers/")[0]
    for name, status in billing_requests(group.split("/resourceGroups/")[0], group):
        report("billing", name, status)

    series = sum(monitored_series(rule) for rule in alert_rules("metricAlerts", "2018-03-01"))
    over = "FAIL " if series > FREE_METRIC_SERIES else ""
    report("alerts", "metric time series in subscription", f"{over}{series} of {FREE_METRIC_SERIES} free")
    report("alerts", "activity log rules (free)", str(len(alert_rules("activityLogAlerts", "2020-10-01"))))
    report("alerts", "log search rules (paid)", str(len(alert_rules("scheduledQueryRules", "2023-12-01"))))

    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
