"""Keep room codes out of the Azure SDK's request logs.

The Cosmos DB SDK logs the partition key header of every request, and the room
code is our partition key. The SDK offers no public option to hide that header.
"""

import logging
import re

# Both loggers write HTTP headers. A filter on a parent logger does not see its children's records.
_SDK_HTTP_LOGGERS = (
    "azure.cosmos._cosmos_http_logging_policy",
    "azure.core.pipeline.policies.http_logging_policy",
)
# The value runs to the end of the line, in combined records and in one-record-per-header mode.
_PARTITION_KEY = re.compile(r"(x-ms-documentdb-partitionkey['\"]?\s*:\s*)[^\r\n]+", re.IGNORECASE)


class _PartitionKeyFilter(logging.Filter):
    """Rewrite the header value. Never drops a record and never raises."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
            redacted = _PARTITION_KEY.sub(r"\1'REDACTED'", message)
        except Exception:  # The logging module reports malformed records itself.
            return True
        if redacted != message:
            record.msg, record.args = redacted, None
        return True


_filter = _PartitionKeyFilter()


def redact_partition_keys_in_sdk_logs() -> None:
    """Install the filter. Repeated calls have no effect."""
    for name in _SDK_HTTP_LOGGERS:
        logging.getLogger(name).addFilter(_filter)
