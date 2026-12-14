"""JSON logs on stdout, one object per line (M2.1, architecture D11).

GKE ships container stdout to Cloud Logging, which parses JSON lines into structured entries
(`severity` is the field it reads for the level).

Only the fields in `LOG_FIELDS` are written from a record's `extra`; anything else is dropped.
That makes it impossible to log a payload, a diff or a token by passing it as an extra by
accident. The message itself is the caller's responsibility: never put PR content, the
signature or the secret in it (architecture §7, "Logs").

Errors from a review job are logged with `error_fields(exc)`: the exception's class name and
its stack frames (file, line, function), never its message, which can quote PR content (a
Pydantic error repeats its input; an engine error may quote a diff). Don't pass `exc_info`
for those: the formatter would print the message (08-m4-plan.md, decision 5).

Uvicorn's own loggers (M6.2, docs/avivops/phase-1/10-m6-plan.md): `uvicorn_log_config()` is
the `log_config` that `python -m avivops` hands to Uvicorn. It sends `uvicorn.error` (startup,
shutdown, tracebacks) and `uvicorn.access` through the same `JsonFormatter` to stdout. By
default they're plain text, and `uvicorn.error` goes to stderr, which GKE files under
severity ERROR. Successful `GET /healthz` access lines (the Kubernetes probes, several a
minute) are dropped; failed probes are still logged.
"""

from __future__ import annotations

import json
import logging
import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

LOGGER_NAME = "avivops"

LOG_FIELDS = (
    "delivery_id",
    "event",
    "action",
    "installation_id",
    "account_id",
    "repo",
    "pr",
    "head_sha",
    "job_id",
    "outcome",
    "reason",
    "status",
    "allowed_accounts",
    "allowed",
    "fields",
    # M3: GitHub calls (metadata only; never a token, JWT or key)
    "repo_id",
    "github_request_id",
    "expires_at",
    "method",
    "path",
    "attempt",
    "wait_s",
    "duration_ms",
    # M4.1: the worker queue
    "replaced_job_id",
    "queued",
    "running",
    "workers",
    "dropped",
    "error_type",
    "stack",
    # M4.2: the review job's summary line
    "comment_id",
    "risk_level",
    "degraded",
)

_HANDLER_MARK = "_avivops_json_handler"
HEALTHZ_PATH = "/healthz"
MAX_STACK_FRAMES = 30  # the innermost frames, where the error happened


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "severity": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for field in LOG_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                entry[field] = value
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def get_logger(name: str = "") -> logging.Logger:
    return logging.getLogger(f"{LOGGER_NAME}.{name}" if name else LOGGER_NAME)


def configure_logging(level: int = logging.INFO) -> None:
    """Give the `avivops` logger one JSON stdout handler. Safe to call more than once."""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False
    if not any(getattr(h, _HANDLER_MARK, False) for h in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        setattr(handler, _HANDLER_MARK, True)
        logger.addHandler(handler)


def error_fields(exc: BaseException) -> dict[str, object]:
    """Log fields for an error, without its message: `error_type` and `stack` (frames only)."""
    frames = traceback.extract_tb(exc.__traceback__)[-MAX_STACK_FRAMES:]
    return {
        "error_type": type(exc).__qualname__,
        "stack": [f"{Path(frame.filename).name}:{frame.lineno} in {frame.name}" for frame in frames],
    }


class HealthzAccessFilter(logging.Filter):
    """Drops Uvicorn access lines for successful `GET`/`HEAD /healthz` requests.

    Uvicorn's access record carries `(client_addr, method, full_path, http_version,
    status_code)` as its args. Anything else passes through unchanged.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not (isinstance(args, tuple) and len(args) == 5):
            return True
        _, method, full_path, _, status = args
        is_probe = method in ("GET", "HEAD") and str(full_path).split("?", 1)[0] == HEALTHZ_PATH
        return not (is_probe and isinstance(status, int) and 200 <= status < 300)


def uvicorn_log_config(level: str = "INFO") -> dict[str, Any]:
    """A `logging.config.dictConfig` for Uvicorn: JSON on stdout, probe lines dropped."""
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"json": {"()": f"{__name__}.JsonFormatter"}},
        "filters": {"healthz": {"()": f"{__name__}.HealthzAccessFilter"}},
        "handlers": {
            "default": {
                "class": "logging.StreamHandler",
                "formatter": "json",
                "stream": "ext://sys.stdout",
            },
            "access": {
                "class": "logging.StreamHandler",
                "formatter": "json",
                "filters": ["healthz"],
                "stream": "ext://sys.stdout",
            },
        },
        "loggers": {
            "uvicorn": {"handlers": ["default"], "level": level, "propagate": False},
            "uvicorn.error": {"level": level},
            "uvicorn.access": {"handlers": ["access"], "level": level, "propagate": False},
        },
    }
