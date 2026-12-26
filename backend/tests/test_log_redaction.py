"""Room codes must not leave the worker in Azure SDK logs, and the metrics in them must."""

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from azure.core.pipeline import PipelineContext, PipelineRequest, PipelineResponse
from azure.core.rest import HttpRequest
from azure.cosmos._cosmos_http_logging_policy import CosmosHttpLoggingPolicy

import pattern_store
from log_redaction import _SDK_HTTP_LOGGERS, _filter, redact_partition_keys_in_sdk_logs
from test_cosmos_configuration import cosmos_settings, sdk  # noqa: F401

COSMOS_LOGGER = _SDK_HTTP_LOGGERS[0]
ROOM_CODE = "NOT-A-REAL-ROOM"
SAMPLES = Path(__file__).resolve().parents[2] / "infra" / "monitoring" / "cosmos_log_samples.json"


def remove_filter():
    for name in _SDK_HTTP_LOGGERS:
        logging.getLogger(name).removeFilter(_filter)


@pytest.fixture(autouse=True)
def start_and_finish_without_the_filter():
    # Other test modules create a client, which installs the filter for the whole process.
    remove_filter()
    yield
    remove_filter()


def log_with_real_sdk_policy():
    """Drive the installed SDK's own logging policy through one request and two responses."""
    policy = CosmosHttpLoggingPolicy()
    http_request = HttpRequest(
        "GET", "https://example.documents.azure.com:443/dbs/chaoscomposer/colls/gameState/docs/room/",
        headers={
            "x-ms-activity-id": "11111111-1111-1111-1111-111111111111",
            "x-ms-documentdb-partitionkey": json.dumps([ROOM_CODE]),
            "x-ms-thinclient-proxy-operation-type": "Read",
            "authorization": "private-token",
        },
    )
    request = PipelineRequest(http_request, PipelineContext(None))
    policy.on_request(request)
    for status, charge in ((200, "1.05"), (429, "0.38")):
        response = SimpleNamespace(status_code=status, headers={
            "x-ms-activity-id": "11111111-1111-1111-1111-111111111111",
            "x-ms-request-charge": charge,
            "x-ms-request-duration-ms": "21.3",
        })
        policy.on_response(request, PipelineResponse(http_request, response, request.context))


def test_real_sdk_records_lose_only_the_room_code(caplog):
    caplog.set_level(logging.INFO, logger=COSMOS_LOGGER)
    log_with_real_sdk_policy()
    before = caplog.messages[:]
    assert ROOM_CODE in before[0], "The SDK no longer logs the partition key in this format; review the filter."
    caplog.clear()

    redact_partition_keys_in_sdk_logs()
    log_with_real_sdk_policy()

    after = caplog.messages
    assert after == [before[0].replace(f"'{json.dumps([ROOM_CODE])}'", "'REDACTED'"), *before[1:]]
    assert ROOM_CODE not in caplog.text
    # check_monitoring.py runs these exact records through the deployed query engine.
    assert after == json.loads(SAMPLES.read_text(encoding="utf-8"))


def test_one_record_per_header_mode_is_redacted(caplog, monkeypatch):
    monkeypatch.setenv("AZURE_SDK_LOGGING_MULTIRECORD", "1")
    caplog.set_level(logging.INFO, logger=COSMOS_LOGGER)
    redact_partition_keys_in_sdk_logs()
    log_with_real_sdk_policy()
    assert ROOM_CODE not in caplog.text
    assert "x-ms-documentdb-partitionkey': 'REDACTED'" in caplog.text
    assert "'x-ms-request-charge': '1.05'" in caplog.text


@pytest.mark.parametrize("name", _SDK_HTTP_LOGGERS)
def test_formatted_and_argument_records_are_redacted_and_kept(name, caplog):
    caplog.set_level(logging.INFO, logger=name)
    redact_partition_keys_in_sdk_logs()
    logger = logging.getLogger(name)
    logger.info("    %r: %r", "x-ms-documentdb-partitionkey", '["NOT-A-REAL-ROOM"]')
    logger.info("'X-MS-DocumentDB-PartitionKey': '[\"NOT-A-REAL-ROOM\"]'\n'next': 'kept'")
    logger.info("100% unrelated")
    logger.info("Response status: %r", 200)
    assert caplog.messages == [
        "    'x-ms-documentdb-partitionkey': 'REDACTED'",
        "'X-MS-DocumentDB-PartitionKey': 'REDACTED'\n'next': 'kept'",
        "100% unrelated",
        "Response status: 200",
    ]


def test_malformed_records_do_not_raise_and_are_not_dropped():
    record = logging.LogRecord("x", logging.INFO, "", 0, "%d %d", ("one",), None)
    assert _filter.filter(record) is True
    assert (record.msg, record.args) == ("%d %d", ("one",))


def test_client_creation_installs_the_filter_once(sdk):  # noqa: F811
    pattern_store.get_chain_repository()
    redact_partition_keys_in_sdk_logs()
    for name in _SDK_HTTP_LOGGERS:
        assert logging.getLogger(name).filters.count(_filter) == 1
