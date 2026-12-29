"""Generate workbook.json from the .kql files in queries/ and the shared parts in shared/.

Run after changing a query or the layout: python infra/monitoring/build_workbook.py
workbook.bicep replaces the __..._ID__ placeholders with resource IDs at deployment.
"""

import json
import re
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).parent
OUTPUT = ROOT / "workbook.json"
TOTAL, MAXIMUM, AVERAGE, COUNT = 1, 3, 4, 7

# Placeholder -> (ARM type, metric namespace)
RESOURCES = {
    "__APP_INSIGHTS_ID__": "microsoft.insights/components",
    "__FUNCTION_APP_ID__": "microsoft.web/sites",
    "__COSMOS_ID__": "microsoft.documentdb/databaseaccounts",
    "__SIGNALR_ID__": "microsoft.signalrservice/signalr",
    "__STORAGE_ID__": "microsoft.storage/storageaccounts",
    "__OPENAI_ID__": "microsoft.cognitiveservices/accounts",
}


def _id(name: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"chaoscomposer-workbook/{name}"))


def read_query(path: Path) -> str:
    """The query, with each "// include shared/x.kql" line replaced by that file."""
    return re.sub(r"^// include (shared/\w+\.kql)$", lambda match: (ROOT / match[1]).read_text(encoding="utf-8").strip(),
                  path.read_text(encoding="utf-8"), flags=re.M)


# What a query uses outside the workbook -> the workbook parameter.
_PARAMETERS = {
    "let grain = 5m;": "let grain = {TimeRange:grain};", 'let operation = "";': 'let operation = "{OperationId}";',
    'let status = "all";': 'let status = "{GameStatus}";', 'let mode = "all";': 'let mode = "{GameMode}";',
    '"CreditTotal"': '"{CreditTotal}"', '"CreditLeft"': '"{CreditLeft}"', '"CreditExpiry"': '"{CreditExpiry}"',
}


def _query(name: str) -> str:
    text = read_query(ROOT / "queries" / f"{name}.kql")
    for default, parameter in _PARAMETERS.items():
        text = text.replace(default, parameter)
    return text


def note(tab: str | None, name: str, markdown: str) -> dict:
    return _on_tab(tab, {"type": 1, "content": {"json": markdown}, "name": name})


def kql(tab: str, name: str, title: str, chart: str = "table", width: int = 100, empty: str = "", **extra) -> dict:
    content = {
        "version": "KqlItem/1.0", "query": _query(name), "size": 0, "title": title,
        "noDataMessage": empty or "No matching telemetry in this time range.", "noDataMessageStyle": 1,
        "timeContextFromParameter": "TimeRange", "showExportToExcel": True,
        "queryType": 0, "resourceType": "microsoft.insights/components",
        "crossComponentResources": ["__APP_INSIGHTS_ID__"], "visualization": chart, **extra,
    }
    return _on_tab(tab, {"type": 3, "content": content, "customWidth": str(width), "name": name})


def metric(tab: str, resource: str, category: str, metric_name: str, aggregation: int, title: str,
           split: str | None = None, width: int = 50) -> dict:
    namespace = RESOURCES[resource]
    series = {"namespace": namespace, "metric": f"{namespace}-{category}-{metric_name}",
              "aggregation": aggregation, "splitBy": split}
    if split:
        series |= {"splitBySortOrder": -1, "splitByLimit": 10}
    name = f"metric_{metric_name}_{split or 'all'}"
    content = {
        "chartId": f"workbook{_id(name)}", "version": "MetricsItem/2.0", "size": 0, "chartType": 2,
        "resourceType": namespace, "metricScope": 0, "resourceIds": [resource],
        "timeContext": {"durationMs": 0}, "timeContextFromParameter": "TimeRange",
        "metrics": [series], "title": title, "gridSettings": {"rowLimit": 10000},
    }
    return _on_tab(tab, {"type": 10, "content": content, "customWidth": str(width), "name": name})


def _on_tab(tab: str | None, item: dict) -> dict:
    if tab:
        item["conditionalVisibility"] = {"parameterName": "Tab", "comparison": "isEqualTo", "value": tab}
    return item


def _tabs(tabs: dict[str, str]) -> dict:
    return {"type": 11, "name": "tabs", "content": {"version": "LinkItem/1.0", "style": "tabs", "links": [
        {"id": _id(value), "cellValue": "Tab", "linkTarget": "parameter", "linkLabel": label,
         "subTarget": value, "style": "link"}
        for value, label in tabs.items()
    ]}}


def _parameters() -> dict:
    durations = [15, 30, 60, 240, 720, 1440, 4320, 10080, 43200]
    return {"type": 9, "name": "parameters", "content": {
        "version": "KqlParameterItem/1.0", "style": "pills", "queryType": 0,
        "resourceType": "microsoft.insights/components",
        "parameters": [
            {"id": _id("TimeRange"), "version": "KqlParameterItem/1.0", "name": "TimeRange", "label": "Time range",
             "type": 4, "isRequired": True, "value": {"durationMs": 86400000},
             "typeSettings": {"selectableValues": [{"durationMs": m * 60000} for m in durations], "allowCustom": True}},
            {"id": _id("OperationId"), "version": "KqlParameterItem/1.0", "name": "OperationId",
             "label": "Operation ID", "type": 1, "value": "",
             "description": "Paste an OperationId from any table to trace it on the Investigate tab."},
        ],
    }}


# --- Cost & Usage. Azure answers these requests with the rights of the person who opens the workbook. The game
# itself has no billing access. Nothing runs until the tab is opened.

def _arm(path: str, version: str, table: str, columns: dict[str, str], body: dict | None = None) -> dict:
    """Settings of a query to Azure Resource Manager."""
    request = {
        "version": "ARMEndpoint/1.0", "data": json.dumps(body) if body else None, "headers": [],
        "method": "POST" if body else "GET", "path": path, "urlParams": [{"key": "api-version", "value": version}],
        "batchDisabled": False, "transformers": [{"type": "jsonpath", "settings": {
            "tablePath": table, "columns": [{"path": source, "columnid": name} for name, source in columns.items()]}}],
    }
    return {"query": json.dumps(request), "queryType": 12}


def billed(name: str, title: str, scope: str, dimension: str, column: str) -> dict:
    """What Azure billed, by one dimension. Cost Management allows few requests, so there are only two of these."""
    body = {
        "type": "ActualCost", "timeframe": "Custom",
        "timePeriod": {"from": "{CostRange:startISO}", "to": "{CostRange:endISO}"},
        "dataset": {"granularity": "None", "aggregation": {
            "totalCostUSD": {"name": "CostUSD", "function": "Sum"}, "totalCost": {"name": "Cost", "function": "Sum"}},
            "grouping": [{"type": "Dimension", "name": dimension}]},
    }
    columns = {column: "$[2]", "Billed ($)": "$[0]", "Billed (local)": "$[1]", "Currency": "$[3]"}
    content = {
        "version": "KqlItem/1.0", "size": 0, "title": title, "visualization": "table", "noDataMessageStyle": 1,
        "noDataMessage": "Not available. Your account needs Cost Management access. If there were too many requests, refresh in a minute.",
        **_arm(f"{scope}/providers/Microsoft.CostManagement/query", "2023-11-01", "$.properties.rows", columns, body),
        "gridSettings": {"sortBy": [{"itemKey": "Billed ($)", "sortOrder": 2}]},
        "sortBy": [{"itemKey": "Billed ($)", "sortOrder": 2}],
    }
    return _on_tab("cost", {"type": 3, "content": content, "customWidth": "50", "name": name})


def compared(name: str, title: str, estimates: str, bill: str) -> dict:
    """Join two panels that are already on the page. This sends no request to Azure."""
    key = _id(name)
    merge = {"version": "Merge/1.0", "merges": [{
        "id": key, "mergeType": "fullouter", "leftTable": estimates, "rightTable": bill, "leftColumn": "Service", "rightColumn": "Service"}],
        "projectRename": [{"originalName": f"[{table}].{column}", "mergedName": label, "fromId": key} for table, column, label in (
            (bill, "Service", "Service"), (bill, "Billed ($)", "Billed by Azure ($)"),
            (estimates, "Estimated bill ($)", "Estimated bill ($)"),
        )]}
    content = {"version": "KqlItem/1.0", "query": json.dumps(merge), "size": 0, "title": title, "queryType": 7, "visualization": "table"}
    return _on_tab("cost", {"type": 3, "content": content, "customWidth": "35", "name": name})


def _cost_parameters() -> dict:
    def hidden(name: str, path: str, version: str, source: str) -> dict:
        return {"id": _id(name), "version": "KqlParameterItem/1.0", "name": name, "type": 1, "isHiddenWhenLocked": True,
                **_arm(path, version, "", {"value": source})}

    def choice(name: str, label: str, options: dict[str, str]) -> dict:
        return {"id": _id(name), "version": "KqlParameterItem/1.0", "name": name, "label": label, "type": 2, "isRequired": True,
                "value": "all", "jsonData": json.dumps([{"value": key, "label": text} for key, text in options.items()])}

    statuses = ("Completed", "In progress", "Cancelled", "Abandoned", "Expired", "Unknown")
    lots = "{BillingProfile}/providers/Microsoft.Consumption/lots"
    credit = "{BillingProfile}/providers/Microsoft.Consumption/credits/balanceSummary"
    durations = [1440, 4320, 10080, 20160, 43200, 86400]
    return _on_tab("cost", {"type": 9, "name": "cost_parameters", "content": {
        "version": "KqlParameterItem/1.0", "style": "pills", "queryType": 0, "resourceType": "microsoft.insights/components",
        "parameters": [
            {"id": _id("CostRange"), "version": "KqlParameterItem/1.0", "name": "CostRange", "label": "Cost period", "type": 4,
             "isRequired": True, "value": {"durationMs": 2592000000},
             "typeSettings": {"selectableValues": [{"durationMs": m * 60000} for m in durations], "allowCustom": True}},
            choice("GameStatus", "Game status", {"all": "All", **{name: name for name in statuses}}),
            choice("GameMode", "Mode", {"all": "All", "player_created": "Player prompts", "ai_secret": "AI prompts", "unknown": "Unknown"}),
            # The profile that pays for this subscription, never another one that the viewer may have.
            hidden("BillingProfile", "__SUBSCRIPTION_ID__/providers/Microsoft.Billing/billingProperty/default", "2024-04-01",
                   "$.properties.billingProfileId"),
            hidden("CreditTotal", lots, "2023-05-01", "$.value[0].properties.originalAmount.value"),
            hidden("CreditExpiry", lots, "2023-05-01", "$.value[0].properties.expirationDate"),
            hidden("CreditLeft", credit, "2023-05-01", "$.properties.balanceSummary.estimatedBalance.value"),
        ],
    }})


COST_NOTE = """**Two kinds of numbers.** *Billed* comes from Azure Cost Management and can be a day or more late. *Estimated* \
is calculated from the game's own telemetry at list prices. All in US dollars, before tax. Student credit pays the bill, so none of it is \
out-of-pocket spending."""

CREDIT_NOTE = """Credit as reported by Microsoft for the whole subscription, including charges that are not on an invoice yet. \
Only people with access to its billing see it. Otherwise ask the \
owner, who can also check the [Azure Sponsorships portal](https://www.microsoftazuresponsorships.com/Balance)."""

GAMES_NOTE = """**Per game.** AI, Cosmos DB request units and Functions time of the requests and queue jobs of that game, from its room until the \
next game there. Functions time is rounded up to a second for each run and ignores that runs can share an instance, so it is an upper estimate. \
SignalR and logs are within free allowances. Storage and the game timer are not divided between games. Games from before game tracking show only what \
the logs still contain. *Expired* means no ending and no activity for two hours."""

STATUS_ICONS = {"gridSettings": {"formatters": [{
    "columnMatch": "Status", "formatter": 18, "formatOptions": {"thresholdsOptions": "icons", "thresholdsGrid": [
        {"operator": "==", "thresholdValue": "OK", "representation": "success", "text": "{0}{1}"},
        {"operator": "==", "thresholdValue": "Check", "representation": "2", "text": "{0}{1}"},
        {"operator": "Default", "thresholdValue": None, "representation": "unknown", "text": "{0}{1}"},
    ]},
}]}}


CREDIT_ICONS = {"gridSettings": {"formatters": [{
    "columnMatch": "Status", "formatter": 18, "formatOptions": {"thresholdsOptions": "icons", "thresholdsGrid": [
        {"operator": "==", "thresholdValue": "OK", "representation": "success", "text": "{0}{1}"},
        {"operator": "==", "thresholdValue": "Low", "representation": "2", "text": "{0}{1}"},
        {"operator": "==", "thresholdValue": "Critical", "representation": "4", "text": "{0}{1}"},
        {"operator": "Default", "thresholdValue": None, "representation": "unknown", "text": "{0}{1}"},
    ]},
}]}}


def build() -> dict:
    app, cosmos, signalr = "__FUNCTION_APP_ID__", "__COSMOS_ID__", "__SIGNALR_ID__"
    storage, openai = "__STORAGE_ID__", "__OPENAI_ID__"
    items = [
        note(None, "title", "# ChaosComposer operations\nHealth, performance, AI use and cost signals for the "
             "deployed game. Empty panels mean that nothing was measured in the selected time range."),
        _parameters(),
        _tabs({"overview": "Overview", "api": "API", "scale": "Scaling", "data": "Data and realtime",
               "ai": "AI", "investigate": "Investigate", "usage": "Usage and cost", "cost": "Cost & Usage"}),

        kql("overview", "health_scorecard", "Health checks", **STATUS_ICONS),
        kql("overview", "api_summary", "Player-facing API"),
        kql("overview", "api_throughput", "API responses by outcome", "barchart", 50),
        kql("overview", "api_latency", "API response time (ms)", "timechart", 50),

        kql("api", "api_routes", "Performance by function"),
        kql("api", "functions_executions", "Invocations by trigger"),
        kql("api", "api_client_errors", "4xx responses", width=50),
        kql("api", "exceptions_by_type", "Exceptions", width=50),

        note("scale", "scale_note", "Set the time range to a load-test window. CosmosRU includes the idle deadline "
             "timer. Trace-based columns are estimates when sampling is active; request columns are exact."),
        kql("scale", "load_test_timeline", "Load, latency, errors and bottlenecks per interval"),
        kql("scale", "functions_instances", "Instances serving requests", "timechart", 50),
        metric("scale", app, "", "InstanceCount", MAXIMUM, "Function App instances (platform)"),
        kql("scale", "instance_resources", "Peak host process CPU (%)", "timechart", 50),
        metric("scale", app, "", "MemoryWorkingSet", MAXIMUM, "Peak instance memory"),

        metric("data", cosmos, "Requests", "TotalRequestUnits", TOTAL, "Cosmos DB request units"),
        metric("data", cosmos, "Requests", "TotalRequests", COUNT, "Cosmos DB requests by status (429 = throttled)",
               "StatusCode"),
        kql("data", "cosmos_by_function", "Cosmos DB use by function"),
        kql("data", "cosmos_errors", "Cosmos DB error responses", width=50),
        metric("data", cosmos, "Requests", "ServerSideLatencyGateway", AVERAGE, "Cosmos DB server latency"),
        metric("data", signalr, "Traffic", "ConnectionCount", MAXIMUM, "SignalR connections"),
        metric("data", signalr, "Traffic", "ConnectionQuotaUtilization", MAXIMUM, "SignalR connection quota used (%)"),
        metric("data", signalr, "Traffic", "MessageCount", TOTAL, "SignalR messages"),
        metric("data", storage, "Transaction", "Transactions", TOTAL, "Storage transactions by result", "ResponseType"),
        metric("data", storage, "Transaction", "SuccessE2ELatency", AVERAGE, "Storage latency"),
        metric("data", storage, "Capacity", "UsedCapacity", AVERAGE, "Storage capacity used"),
        kql("data", "queue_jobs", "Background evaluation jobs",
            empty="No background AI jobs ran in this period."),

        kql("ai", "ai_summary", "AI use by feature"),
        kql("ai", "ai_tokens", "Tokens by feature", "barchart", 50),
        kql("ai", "ai_latency", "AI p95 latency by operation, including retries (ms)", "timechart", 50),
        kql("ai", "ai_reliability", "Failures, retries and rate limits", width=50),
        kql("ai", "ai_fallbacks", "Fallbacks served to players", width=50,
            empty="No fallback was recorded. Features emit ai_fallback once the AI prompt release is deployed."),
        kql("ai", "ai_correlation", "AI calls and the requests that made them"),
        metric("ai", openai, "Azure OpenAI - HTTP Requests", "AzureOpenAIRequests", TOTAL,
               "Azure OpenAI requests by status (platform)", "StatusCode"),
        metric("ai", openai, "Azure OpenAI - Usage", "TokenTransaction", TOTAL,
               "Azure OpenAI tokens by deployment (platform)", "ModelDeploymentName"),

        kql("investigate", "api_failures", "Latest failed requests"),
        kql("investigate", "operation_trace", "Trace of the chosen operation, or the slowest request if none is chosen"),
        kql("investigate", "warnings_and_errors", "Application and host warnings"),

        note("usage", "usage_note", "Billed amounts are in Cost Management. These panels show what drives them. "
             "Log Analytics includes 5 GB of ingestion per billing account each month."),
        metric("usage", app, "", "OnDemandFunctionExecutionCount", TOTAL, "Function executions"),
        metric("usage", app, "", "OnDemandFunctionExecutionUnits", TOTAL, "Function execution units (MB-ms)"),
        kql("usage", "telemetry_volume", "Log ingestion per day (MB)", "barchart"),

        _cost_parameters(),
        note("cost", "cost_note", COST_NOTE),
        kql("cost", "cost_credit", "Azure for Students credit", timeContextFromParameter="CostRange", **CREDIT_ICONS),
        note("cost", "credit_note", CREDIT_NOTE),
        billed("billed_groups", "Billed: whole subscription by resource group", "__SUBSCRIPTION_ID__", "ResourceGroupName", "Resource group"),
        billed("billed_services", "Billed: ChaosComposer by service (Foundry Models is Azure OpenAI)", "__RESOURCE_GROUP_ID__", "ServiceName", "Service"),
        kql("cost", "cost_services", "Estimated: ChaosComposer by service", width=65, timeContextFromParameter="CostRange"),
        compared("cost_compared", "Billed and estimated", "cost_services", "billed_services"),
        kql("cost", "cost_summary", "Games and cost efficiency", width=50, timeContextFromParameter="CostRange"),
        kql("cost", "cost_trend", "Estimated cost per day ($)", "barchart", 50, timeContextFromParameter="CostRange"),
        kql("cost", "cost_games", "Games", empty="No game started in this period.", timeContextFromParameter="CostRange"),
        note("cost", "games_note", GAMES_NOTE),
    ]
    return {"version": "Notebook/1.0", "items": items, "fallbackResourceIds": ["__APP_INSIGHTS_ID__"],
            "$schema": "https://github.com/Microsoft/Application-Insights-Workbooks/blob/master/schema/workbook.json"}


def render() -> str:
    return json.dumps(build(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8", newline="\n")
    print(f"Wrote {OUTPUT}")
