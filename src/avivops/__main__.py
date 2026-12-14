"""The container entrypoint (M5.1): `python -m avivops`.

Design: docs/avivops/phase-1/09-m5-plan.md (M5.1, decisions 1–2). Uvicorn's command line
doesn't read `PORT`, the variable container platforms use, so this reads it (default 8080),
binds all interfaces and runs the same app as `uvicorn avivops.app:app`. It's started in
exec form, with no shell in between, so SIGTERM reaches Uvicorn and the app's lifespan
shutdown drains the worker queue.

Uvicorn's own log lines use the service's JSON format on stdout (M6.2,
`avivops.logging.uvicorn_log_config`), so Cloud Logging parses them like ours.

Everything else stays in the app: settings, the fail-fast startup checks and the drain all
live in its lifespan. Local runs without a container are unchanged
(`uv run --env-file .env uvicorn avivops.app:app --port 8000`).
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from typing import Any

import uvicorn

from avivops.logging import uvicorn_log_config

APP = "avivops.app:app"
HOST = "0.0.0.0"  # inside a container; the port is published, or not, by the runtime
PORT_VAR = "PORT"
DEFAULT_PORT = 8080
_MIN_PORT, _MAX_PORT = 1, 65_535


class PortError(ValueError):
    """`PORT` isn't a valid TCP port. The message names the variable, never its value."""


def parse_port(env: Mapping[str, str]) -> int:
    """`PORT` → port number. Unset or blank → 8080; anything not in 1–65535 → `PortError`."""
    raw = env.get(PORT_VAR, "").strip()
    if not raw:
        return DEFAULT_PORT
    if not raw.isdigit() or not _MIN_PORT <= int(raw) <= _MAX_PORT:
        raise PortError(f"{PORT_VAR} must be a whole number from {_MIN_PORT} to {_MAX_PORT}")
    return int(raw)


def main(
    env: Mapping[str, str] | None = None,
    run: Callable[..., Any] = uvicorn.run,
) -> None:
    """Start the service. `env` and `run` are for tests (defaults: the process, Uvicorn)."""
    env = os.environ if env is None else env
    try:
        port = parse_port(env)
    except PortError as exc:
        print(f"avivops: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    run(APP, host=HOST, port=port, log_config=uvicorn_log_config())


if __name__ == "__main__":
    main()
