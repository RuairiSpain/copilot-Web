"""Allowlisted structured logging without financial values, recipient PII or secrets."""

import json
import logging
from datetime import UTC, datetime

CONTEXT_FIELDS = (
    "event_code",
    "run_id",
    "attempt_id",
    "job_id",
    "snapshot_id",
    "notification_id",
    "operation_id",
    "environment",
    "stage",
    "duration_ms",
    "retryable",
    "partition",
    "issue_code",
    "issue_count",
    "published_partition_count",
)


class EventFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Exception messages and interpolated arguments may contain source values or PII.
        event = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "component": record.name,
            "event": getattr(record, "event_code", "application_event"),
        }
        event.update({key: getattr(record, key) for key in CONTEXT_FIELDS if hasattr(record, key)})
        if record.exc_info and record.exc_info[0]:
            event["exception_type"] = record.exc_info[0].__name__
        return json.dumps(event, default=str)


def configure_logging() -> None:
    logger = logging.getLogger("pwc_kpi_forecasting")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(EventFormatter())
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
