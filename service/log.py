"""JSON lines with `timestamp`, `level` and `message`, as apps in every language write them."""

import json
import logging
import re
import uuid
from collections.abc import Mapping
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import TextIO, override

from service.traces import trace_id

type Fields = Mapping[str, str | int | float]

# The ID of the request that is being served: every line that is logged meanwhile has it.
request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

_LEVELS: Mapping[int, str] = {logging.WARNING: "WARN", logging.CRITICAL: "ERROR"}
_FIT_FOR_LOG = re.compile(r"[!-~]{1,64}")


LOGGER = logging.getLogger("service")


class JsonFormatter(logging.Formatter):
    @override
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, str | int | float] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": _LEVELS.get(record.levelno, record.levelname),
            "message": record.getMessage(),
        }
        if (current := request_id.get()) is not None:
            line["request_id"] = current
        if (trace := trace_id()) is not None:
            line["trace_id"] = trace
        line |= getattr(record, "fields", {})
        if record.exc_info:
            line["error"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False, separators=(",", ":"))


def log(level: int, message: str, fields: Fields) -> None:
    LOGGER.log(level, message, extra={"fields": fields})


def configure(level: int, out: TextIO) -> None:
    """Sends the lines of every logger to `out`. A line is flushed at once: the last one must not be lost."""
    handler = logging.StreamHandler(out)
    handler.setFormatter(JsonFormatter())
    # Of libraries only the warnings: the HTTP client logs every URL it calls, with the query.
    logging.basicConfig(level=max(level, logging.WARNING), handlers=[handler], force=True)
    LOGGER.setLevel(level)
    logging.captureWarnings(capture=True)


def request_id_from(header: str | None) -> str:
    """The ID the gateway gave the request, or a new one when there is none fit for a log."""
    return header if header is not None and _FIT_FOR_LOG.fullmatch(header) else str(uuid.uuid4())
