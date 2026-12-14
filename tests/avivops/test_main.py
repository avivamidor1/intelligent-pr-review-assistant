"""AvivOps M5.1: the container entrypoint `python -m avivops` (PORT handling). Offline:
Uvicorn is replaced by a recorder, so no server starts. Uvicorn's log config (M6.2) is
tested in test_uvicorn_logging.py."""

from __future__ import annotations

from typing import Any

import pytest

from avivops.__main__ import APP, DEFAULT_PORT, HOST, PortError, main, parse_port
from avivops.logging import uvicorn_log_config


class RecordingRun:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def __call__(self, *args: Any, **kwargs: Any) -> None:
        self.calls.append((args, kwargs))


def test_default_port_when_unset_or_blank() -> None:
    assert DEFAULT_PORT == 8080
    assert parse_port({}) == DEFAULT_PORT
    assert parse_port({"PORT": ""}) == DEFAULT_PORT
    assert parse_port({"PORT": "   "}) == DEFAULT_PORT


@pytest.mark.parametrize(("raw", "port"), [("1", 1), ("8000", 8000), (" 9090 ", 9090), ("65535", 65535)])
def test_valid_ports(raw: str, port: int) -> None:
    assert parse_port({"PORT": raw}) == port


@pytest.mark.parametrize("raw", ["0", "65536", "-1", "80.5", "eighty", "8080abc", "1e3"])
def test_invalid_ports_name_the_variable_not_the_value(raw: str) -> None:
    with pytest.raises(PortError) as excinfo:
        parse_port({"PORT": raw})
    message = str(excinfo.value)
    assert "PORT" in message
    assert raw not in message


def test_main_runs_the_service_app_on_all_interfaces() -> None:
    run = RecordingRun()
    main({"PORT": "9000"}, run=run)
    assert run.calls == [((APP,), {"host": HOST, "port": 9000, "log_config": uvicorn_log_config()})]
    assert APP == "avivops.app:app"
    assert HOST == "0.0.0.0"


def test_main_uses_the_default_port() -> None:
    run = RecordingRun()
    main({}, run=run)
    assert run.calls[0][1]["port"] == DEFAULT_PORT


def test_main_exits_with_a_message_on_a_bad_port(capsys: pytest.CaptureFixture[str]) -> None:
    run = RecordingRun()
    with pytest.raises(SystemExit) as excinfo:
        main({"PORT": "99999"}, run=run)
    assert excinfo.value.code == 2
    assert run.calls == []
    err = capsys.readouterr().err
    assert "PORT" in err
    assert "99999" not in err


def test_the_app_target_imports_without_environment() -> None:
    """The string handed to Uvicorn must resolve; importing the app needs no variables."""
    module_name, attr = APP.split(":")
    module = __import__(module_name, fromlist=[attr])
    assert getattr(module, attr) is not None
