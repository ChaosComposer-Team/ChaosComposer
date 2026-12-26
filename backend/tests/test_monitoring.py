"""Offline checks for infra/monitoring. check_monitoring.py covers the live Azure side."""

import json
import logging
import re
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

import ai_service
from ai_service import AIRequestError, AIResponseError, AITimeoutError, get_ai_service, record_ai_fallback
from test_ai_service import INVOCATION_ID, PRIVATE_TEXT, azure, chat, settings  # noqa: F401

MONITORING = Path(__file__).resolve().parents[2] / "infra" / "monitoring"
QUERY_FILES = sorted(MONITORING.glob("queries/*.kql")) + sorted(MONITORING.glob("optional-paid-log-alerts/*.kql"))
SAMPLES = (MONITORING / "telemetry_samples.txt").read_text(encoding="utf-8").splitlines()


@pytest.fixture
def builder(monkeypatch):
    monkeypatch.syspath_prepend(str(MONITORING))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    import build_workbook
    return build_workbook


def test_ai_service_emits_the_documented_telemetry(azure, monkeypatch, caplog):  # noqa: F811
    """The live checker feeds these same lines to the KQL engine, so both sides stay in step."""
    transport, *_ = azure
    transport.side_effect = [
        chat(), httpx.Response(429, headers={"retry-after-ms": "350"}), httpx.ReadTimeout("simulated"),
    ]
    monkeypatch.setattr(ai_service, "sleep", Mock())
    monkeypatch.setattr(ai_service, "monotonic", lambda: 0.0)
    caplog.set_level(logging.INFO, logger="ai_service")

    service = get_ai_service()
    service.generate_text(PRIVATE_TEXT, correlation_id=INVOCATION_ID, feature="prompt_suggestions")
    with pytest.raises(AITimeoutError) as caught:
        service.embed_text(PRIVATE_TEXT, correlation_id=INVOCATION_ID)
    record_ai_fallback("secret_challenges", caught.value, INVOCATION_ID)
    monkeypatch.setattr(ai_service, "_service", None)
    monkeypatch.delenv("AZURE_OPENAI_ENDPOINT")
    with pytest.raises(ai_service.AIConfigurationError):
        get_ai_service()

    assert [r.getMessage() for r in caplog.records if r.name == "ai_service"] == SAMPLES


@pytest.mark.parametrize("label", [PRIVATE_TEXT, "Prompt", "", "x" * 41, "a=b", "line\nbreak", "label\n", 7])
def test_free_text_cannot_be_used_as_a_feature_label(azure, caplog, label):  # noqa: F811
    transport, *_ = azure
    with pytest.raises(AIRequestError, match="feature"):
        get_ai_service().generate_text("Hello", feature=label)
    transport.assert_not_called()

    record_ai_fallback(label, label, PRIVATE_TEXT)
    assert caplog.messages[-1] == "ai_fallback feature=invalid reason=invalid correlation_id=invalid"


def test_fallback_accepts_an_error_code_or_exception(caplog):
    record_ai_fallback("prompt_suggestions", "rate_limited")
    record_ai_fallback("prompt_suggestions", AIResponseError(PRIVATE_TEXT), str(INVOCATION_ID))
    assert caplog.messages == [
        "ai_fallback feature=prompt_suggestions reason=rate_limited correlation_id=None",
        f"ai_fallback feature=prompt_suggestions reason=invalid_response correlation_id={INVOCATION_ID}",
    ]


@pytest.mark.parametrize("path", QUERY_FILES, ids=lambda path: f"{path.parent.name}/{path.stem}")
def test_queries_use_events_and_fields_that_the_application_logs(path):
    query = path.read_text(encoding="utf-8")
    samples = [*SAMPLES, "queue_job job_type=x job_id=x outcome=x attempt=1 queue_ms=1 duration_ms=1"]
    fields = {}
    for line in samples:
        event, *pairs = line.split(" ")
        fields.setdefault(event, set()).update(pair.split("=")[0] for pair in pairs)
    events = re.findall(r'"((?:ai|queue)_[a-z]+) "', query)
    assert set(events) <= set(fields)
    for columns in re.findall(r"parse-kv message as \(([^)]*)\)", query):
        assert events, "parse-kv must be limited to known events"
        available = set().union(*(fields[event] for event in events))
        assert {column.split(":")[0].strip() for column in columns.split(",")} <= available


def test_workbook_is_generated_from_the_queries_and_has_no_resource_ids(builder):
    text = (MONITORING / "workbook.json").read_text(encoding="utf-8")
    assert text == builder.render(), "Run python infra/monitoring/build_workbook.py"
    assert "/subscriptions/" not in text
    workbook = json.loads(text)
    names = [item["name"] for item in workbook["items"]]
    assert len(names) == len(set(names))
    assert {path.stem for path in MONITORING.glob("queries/*.kql")} <= set(names)
    bicep = (MONITORING / "workbook.bicep").read_text(encoding="utf-8")
    assert set(re.findall(r"__[A-Z_]+_ID__", text)) <= set(re.findall(r"__[A-Z_]+_ID__", bicep))


def test_free_alerts_cannot_create_billable_rules_or_exceed_the_allowance():
    bicep = (MONITORING / "free-alerts.bicep").read_text(encoding="utf-8")
    assert set(re.findall(r"^resource \w+ '([^@']+)@", bicep, re.M)) == {
        "Microsoft.Insights/metricAlerts", "Microsoft.Insights/activityLogAlerts",
    }
    assert set(re.findall(r"criterionType: '(\w+)'", bicep)) == {"StaticThresholdCriterion"}
    # One time series per condition: a single resource, and exactly one value per dimension.
    dimensions = re.findall(r"dimensions: \[(.*)\]", bicep)
    assert len(dimensions) == len(re.findall(r"^\s+metric: '", bicep, re.M)) == 8
    for dimension in filter(None, dimensions):
        assert re.fullmatch(r"\{ name: '[\w/]+', operator: 'Include', values: \['\w+'\] \}", dimension)
    assert "scopes: [alert.resourceId]" in bicep


@pytest.mark.parametrize("name", ["free-alerts", "optional-paid-log-alerts"])
def test_alert_templates_have_no_default_recipient(name):
    bicep = (MONITORING / f"{name}.bicep").read_text(encoding="utf-8")
    assert "param actionGroupIds array = []" in bicep
    assert "actionGroups@" not in bicep
    assert "/subscriptions/" not in bicep


def test_paid_alerts_need_explicit_acceptance():
    bicep = (MONITORING / "optional-paid-log-alerts.bicep").read_text(encoding="utf-8")
    assert "@allowed([true])\nparam acceptMonthlyCharges bool\n" in bicep.replace("\r\n", "\n")
    used = set(re.findall(r"loadTextContent\('optional-paid-log-alerts/(\w+)\.kql'\)", bicep))
    assert used == {path.stem for path in MONITORING.glob("optional-paid-log-alerts/*.kql")}
