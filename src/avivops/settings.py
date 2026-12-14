"""Service settings from environment variables, validated at startup (M2.1).

Design: docs/avivops/phase-1/06-m2-plan.md ("Settings"). A missing or invalid value stops the
process at startup (architecture §8, "fail fast"), with an error that names the variable but
never repeats its value, since that value may be the secret.

Deny by default: `AVIVOPS_ALLOWED_ACCOUNT_IDS` must be set, so a deploy that forgets it fails
visibly, but it may be empty, and an empty list lets no account through (architecture D2).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    SecretStr,
    ValidationError,
)

ENV_PREFIX = "AVIVOPS_"

# GitHub caps webhook payloads at 25 MB and doesn't deliver larger ones.
DEFAULT_MAX_BODY_BYTES = 25 * 1024 * 1024
DEFAULT_DEDUPE_SIZE = 10_000
MIN_SECRET_LENGTH = 16

LOG_LEVELS = frozenset({"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"})


class SettingsError(ValueError):
    """The environment doesn't hold a valid configuration. Names variables, never values."""


class Settings(BaseModel):
    """The validated configuration. Frozen: nothing changes it after startup."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    webhook_secret: SecretStr = Field(min_length=MIN_SECRET_LENGTH)
    allowed_account_ids: frozenset[PositiveInt]
    max_body_bytes: PositiveInt = DEFAULT_MAX_BODY_BYTES
    dedupe_size: PositiveInt = DEFAULT_DEDUPE_SIZE
    log_level: str = "INFO"


def _env_name(field: str) -> str:
    return ENV_PREFIX + field.upper()


def _parse_account_ids(raw: str) -> frozenset[int]:
    """`"123, 456"` → {123, 456}. Empty (or only commas/spaces) → nobody. Any bad entry fails."""
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit() or int(part) <= 0:
            raise SettingsError(
                f"{_env_name('allowed_account_ids')} must be comma-separated positive integers "
                "(GitHub account IDs)"
            )
        ids.add(int(part))
    return frozenset(ids)


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Read and validate the settings. `env` defaults to the process environment."""
    env = os.environ if env is None else env

    missing = [
        _env_name(name)
        for name in ("webhook_secret", "allowed_account_ids")
        if _env_name(name) not in env
    ]
    if missing:
        raise SettingsError(f"missing required environment variable(s): {', '.join(missing)}")

    values: dict[str, object] = {
        "webhook_secret": env[_env_name("webhook_secret")],
        "allowed_account_ids": _parse_account_ids(env[_env_name("allowed_account_ids")]),
    }
    for name in ("max_body_bytes", "dedupe_size"):
        raw = env.get(_env_name(name), "").strip()
        if raw:
            if not raw.isdigit():
                raise SettingsError(f"{_env_name(name)} must be a positive integer")
            values[name] = int(raw)
    level = env.get(_env_name("log_level"), "").strip().upper()
    if level:
        if level not in LOG_LEVELS:
            raise SettingsError(
                f"{_env_name('log_level')} must be one of {', '.join(sorted(LOG_LEVELS))}"
            )
        values["log_level"] = level

    try:
        return Settings(**values)
    except ValidationError as exc:
        # Pydantic's message can include the input value. Name the variables only.
        names = sorted({_env_name(str(err["loc"][0])) for err in exc.errors() if err["loc"]})
        hint = f" ({_env_name('webhook_secret')}: at least {MIN_SECRET_LENGTH} characters)"
        detail = hint if _env_name("webhook_secret") in names else ""
        raise SettingsError(f"invalid value for {', '.join(names)}{detail}") from None


def log_level_number(settings: Settings) -> int:
    return logging.getLevelNamesMapping()[settings.log_level]
