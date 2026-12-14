"""AvivOps M2.1: app startup, /healthz and JSON logging. Offline.

These tests inject M2's recording queue, so no review pipeline is built; the M4 startup
(GitHub App settings, Anthropic key, worker queue) is tested in test_service_flow.py.
"""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from avivops.app import create_app
from avivops.logging import JsonFormatter, configure_logging
from avivops.queue import RecordingJobQueue
from avivops.settings import Settings, SettingsError

SECRET = "test-secret-0123456789"


def _settings(ids: frozenset[int] = frozenset({101})) -> Settings:
    return Settings(webhook_secret=SECRET, allowed_account_ids=ids)


def test_healthz() -> None:
    with TestClient(create_app(_settings(), RecordingJobQueue())) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_no_public_api_docs() -> None:
    with TestClient(create_app(_settings(), RecordingJobQueue())) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404


def test_startup_fails_on_bad_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AVIVOPS_WEBHOOK_SECRET", raising=False)
    monkeypatch.setenv("AVIVOPS_ALLOWED_ACCOUNT_IDS", "101")
    with pytest.raises(SettingsError, match="AVIVOPS_WEBHOOK_SECRET"), TestClient(create_app()):
        pass


def test_startup_reads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AVIVOPS_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("AVIVOPS_ALLOWED_ACCOUNT_IDS", "101,202")
    app = create_app(queue=RecordingJobQueue())
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert app.state.settings.allowed_account_ids == frozenset({101, 202})


def test_empty_allowlist_warns(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="avivops"):
        logging.getLogger("avivops").addHandler(caplog.handler)
        try:
            with TestClient(create_app(_settings(frozenset()), RecordingJobQueue())):
                pass
        finally:
            logging.getLogger("avivops").removeHandler(caplog.handler)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("empty account allowlist" in r.getMessage() for r in warnings)
    assert all(SECRET not in r.getMessage() for r in caplog.records)


def _record(**extra: object) -> logging.LogRecord:
    record = logging.LogRecord("avivops.test", logging.INFO, __file__, 1, "hello %s", ("x",), None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_json_formatter_shape_and_allowed_fields() -> None:
    line = JsonFormatter().format(_record(delivery_id="d-1", pr=7, outcome="queued"))
    entry = json.loads(line)
    assert entry["msg"] == "hello x"
    assert entry["severity"] == "INFO"
    assert entry["logger"] == "avivops.test"
    assert entry["ts"].endswith("+00:00")
    assert (entry["delivery_id"], entry["pr"], entry["outcome"]) == ("d-1", 7, "queued")
    assert "\n" not in line


def test_json_formatter_drops_unknown_extras() -> None:
    entry = json.loads(JsonFormatter().format(_record(body="SECRET DIFF", token="ghs_x")))
    assert "body" not in entry and "token" not in entry
    assert "SECRET DIFF" not in json.dumps(entry)


def test_configure_logging_is_idempotent() -> None:
    logger = logging.getLogger("avivops")
    before = list(logger.handlers)
    try:
        configure_logging()
        configure_logging()
        added = [h for h in logger.handlers if h not in before]
        assert len(added) <= 1
        assert sum(isinstance(h.formatter, JsonFormatter) for h in logger.handlers) == 1
    finally:
        for handler in [h for h in logger.handlers if h not in before]:
            logger.removeHandler(handler)
