"""AvivOps M6.2: Uvicorn's own log lines as JSON on stdout, probe access lines dropped.
Offline: the config is applied with `logging.config.dictConfig` and records are logged
directly to Uvicorn's loggers; no server starts."""

from __future__ import annotations

import io
import json
import logging
import logging.config
from collections.abc import Iterator

import pytest

from avivops.logging import HealthzAccessFilter, uvicorn_log_config

UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


@pytest.fixture
def uvicorn_json() -> Iterator[io.StringIO]:
    """Apply the config, point its handlers at a buffer instead of stdout, then restore."""
    saved = {
        name: (lg.handlers[:], lg.level, lg.propagate, lg.filters[:])
        for name in UVICORN_LOGGERS
        for lg in [logging.getLogger(name)]
    }
    logging.config.dictConfig(uvicorn_log_config())
    buffer = io.StringIO()
    for name in ("uvicorn", "uvicorn.access"):
        for handler in logging.getLogger(name).handlers:
            assert isinstance(handler, logging.StreamHandler)
            handler.setStream(buffer)
    yield buffer
    for name, (handlers, level, propagate, filters) in saved.items():
        lg = logging.getLogger(name)
        lg.handlers[:], lg.filters[:] = handlers, filters
        lg.setLevel(level)
        lg.propagate = propagate


def test_all_uvicorn_output_goes_to_stdout() -> None:
    """Nothing on stderr, which GKE files under severity ERROR when it isn't JSON."""
    handlers = uvicorn_log_config()["handlers"]
    assert {h["stream"] for h in handlers.values()} == {"ext://sys.stdout"}
    assert {h["formatter"] for h in handlers.values()} == {"json"}


def _access(method: str, path: str, status: int) -> None:
    # The same message and args Uvicorn's httptools/h11 protocols log.
    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d', "10.0.0.1:5000", method, path, "1.1", status
    )


def _lines(buffer: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in buffer.getvalue().splitlines() if line.strip()]


def test_server_lines_are_json_with_their_severity(uvicorn_json) -> None:
    logging.getLogger("uvicorn.error").info("Started server process [%d]", 1)
    logging.getLogger("uvicorn.error").warning("something odd")
    entries = _lines(uvicorn_json)
    assert [(e["severity"], e["logger"], e["msg"]) for e in entries] == [
        ("INFO", "uvicorn.error", "Started server process [1]"),
        ("WARNING", "uvicorn.error", "something odd"),
    ]


def test_access_lines_are_json(uvicorn_json) -> None:
    _access("POST", "/webhooks/github", 202)
    entries = _lines(uvicorn_json)
    assert len(entries) == 1
    assert entries[0]["logger"] == "uvicorn.access"
    assert entries[0]["severity"] == "INFO"
    assert entries[0]["msg"] == '10.0.0.1:5000 - "POST /webhooks/github HTTP/1.1" 202'


def test_successful_probe_lines_are_dropped(uvicorn_json) -> None:
    _access("GET", "/healthz", 200)
    _access("HEAD", "/healthz?x=1", 200)
    _access("GET", "/healthz", 503)  # a failing probe stays visible
    _access("GET", "/healthzz", 200)
    entries = _lines(uvicorn_json)
    assert [e["msg"] for e in entries] == [
        '10.0.0.1:5000 - "GET /healthz HTTP/1.1" 503',
        '10.0.0.1:5000 - "GET /healthzz HTTP/1.1" 200',
    ]


def test_extras_outside_the_allowlist_are_not_written(uvicorn_json) -> None:
    """Uvicorn passes `color_message` as an extra; like any unknown field, it's dropped."""
    logging.getLogger("uvicorn.error").info("Uvicorn running", extra={"color_message": "x"})
    entries = _lines(uvicorn_json)
    assert "color_message" not in entries[0]


@pytest.mark.parametrize(
    "args",
    [None, (), ("a", "b"), ("10.0.0.1:5000", "GET", "/healthz", "1.1", "200")],
)
def test_filter_passes_anything_that_isnt_a_successful_probe_record(args) -> None:
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "msg", args, None)
    assert HealthzAccessFilter().filter(record) is True


def test_level_is_configurable() -> None:
    config = uvicorn_log_config("WARNING")
    assert {name: logger["level"] for name, logger in config["loggers"].items()} == dict.fromkeys(
        UVICORN_LOGGERS, "WARNING"
    )
