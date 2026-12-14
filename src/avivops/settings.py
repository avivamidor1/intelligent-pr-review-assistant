"""Service settings from environment variables, validated at startup (M2.1).

Design: docs/avivops/phase-1/06-m2-plan.md ("Settings"). A missing or invalid value stops the
process at startup (architecture §8, "fail fast"), with an error that names the variable but
never repeats its value, since that value may be the secret.

The review worker queue's settings (M4.1, docs/avivops/phase-1/08-m4-plan.md) are optional,
with defaults: workers, waiting-queue size, the job deadline and the shutdown drain timeout.

Deny by default: `AVIVOPS_ALLOWED_ACCOUNT_IDS` must be set, so a deploy that forgets it fails
visibly, but it may be empty, and an empty list lets no account through (architecture D2).

The GitHub App's own settings (M3.2, docs/avivops/phase-1/07-m3-plan.md) are a separate
`GitHubAppSettings`, loaded only where GitHub is called: the client ID (the JWT issuer, as
GitHub recommends) and the path of the App's private key. The key file is read and parsed at
load time, so a wrong file stops the process at startup, not at the first review.

Secrets as files (M6.1, docs/avivops/phase-1/10-m6-plan.md, decision 1): in GKE the Secret
Manager add-on mounts secrets as files, so a secret variable `X` may instead be given as
`X_FILE`, the path of a file holding it (`secret_from_env`). Setting both is an error. The
file's surrounding whitespace is stripped, so a trailing newline doesn't change the secret.
Used for `AVIVOPS_WEBHOOK_SECRET` here and for `ANTHROPIC_API_KEY` in the app's startup.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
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
FILE_SUFFIX = "_FILE"
# Webhook secrets and API keys are tens to hundreds of bytes. A larger file is the wrong file.
MAX_SECRET_FILE_BYTES = 64 * 1024

# The review worker queue (M4.1, docs/avivops/phase-1/08-m4-plan.md "New settings").
DEFAULT_WORKERS = 2  # reviews are I/O-bound (~40 s, mostly waiting on Claude)
DEFAULT_QUEUE_SIZE = 20  # waiting jobs (distinct PRs); full → 503, re-deliverable (D3)
DEFAULT_JOB_TIMEOUT_S = 600  # the job's deadline (architecture §8: 10 minutes)
DEFAULT_DRAIN_TIMEOUT_S = 90  # shutdown waits this long for running reviews (M6: grace period above it)

# The queue settings' ranges (inclusive), also named in the error message: bounds aren't secret.
_BOUNDED_INTS: dict[str, tuple[int, int]] = {
    "workers": (1, 8),
    "queue_size": (1, 1_000),
    "job_timeout_s": (60, 3_600),
    "drain_timeout_s": (0, 600),
}

LOG_LEVELS = frozenset({"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"})


def _bounded(name: str, default: int) -> Any:
    low, high = _BOUNDED_INTS[name]
    return Field(default, ge=low, le=high)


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
    workers: int = _bounded("workers", DEFAULT_WORKERS)
    queue_size: int = _bounded("queue_size", DEFAULT_QUEUE_SIZE)
    job_timeout_s: int = _bounded("job_timeout_s", DEFAULT_JOB_TIMEOUT_S)
    drain_timeout_s: int = _bounded("drain_timeout_s", DEFAULT_DRAIN_TIMEOUT_S)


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


def _read_small_file(raw_path: str, var: str, max_bytes: int, what: str) -> bytes:
    """The bytes of the file `var` names (`~` expanded). Errors name `var`, never the path's
    contents. `what` names the expected content in the size error."""
    path = Path(raw_path.strip()).expanduser()
    try:
        if not path.is_file():
            raise SettingsError(f"{var}: no file at the given path")
        if path.stat().st_size > max_bytes:
            raise SettingsError(f"{var}: the file is too large to be {what}")
        return path.read_bytes()
    except OSError:
        raise SettingsError(f"{var}: the file can't be read") from None


def secret_from_env(env: Mapping[str, str], var: str) -> str | None:
    """The secret `var`, from the variable itself or from the file `var_FILE` names.

    `None` when neither is set. A non-blank `var` and a `var_FILE` together are an error, so
    there's never a question which one is used. The file must be UTF-8 text; its surrounding
    whitespace is stripped (a trailing newline from `--data-file` or a paste). An empty file
    is an error. The value of `var` itself is returned as given, as before M6.1.
    """
    file_var = var + FILE_SUFFIX
    path = env.get(file_var, "").strip()
    if not path:
        return env.get(var)
    if env.get(var, "").strip():
        raise SettingsError(f"set only one of {var} and {file_var}")
    data = _read_small_file(path, file_var, MAX_SECRET_FILE_BYTES, "a secret")
    try:
        value = data.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise SettingsError(f"{file_var}: the file isn't UTF-8 text") from None
    if not value:
        raise SettingsError(f"{file_var}: the file is empty")
    return value


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Read and validate the settings. `env` defaults to the process environment."""
    env = os.environ if env is None else env

    secret_var, ids_var = _env_name("webhook_secret"), _env_name("allowed_account_ids")
    webhook_secret = secret_from_env(env, secret_var)
    missing = []
    if webhook_secret is None:
        missing.append(f"{secret_var} (or {secret_var}{FILE_SUFFIX})")
    if ids_var not in env:
        missing.append(ids_var)
    if missing:
        raise SettingsError(f"missing required environment variable(s): {', '.join(missing)}")
    assert webhook_secret is not None

    values: dict[str, object] = {
        "webhook_secret": webhook_secret,
        "allowed_account_ids": _parse_account_ids(env[ids_var]),
    }
    for name in ("max_body_bytes", "dedupe_size", *_BOUNDED_INTS):
        raw = env.get(_env_name(name), "").strip()
        if raw:
            if not raw.isdigit():
                kind = "a whole number" if name == "drain_timeout_s" else "a positive integer"
                raise SettingsError(f"{_env_name(name)} must be {kind}")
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
        fields = sorted({str(err["loc"][0]) for err in exc.errors() if err["loc"]})
        hints = []
        if "webhook_secret" in fields:
            hints.append(f"{_env_name('webhook_secret')}: at least {MIN_SECRET_LENGTH} characters")
        hints += [
            f"{_env_name(name)}: {low}–{high}"
            for name, (low, high) in _BOUNDED_INTS.items()
            if name in fields
        ]
        detail = f" ({'; '.join(hints)})" if hints else ""
        names = ", ".join(_env_name(name) for name in fields)
        raise SettingsError(f"invalid value for {names}{detail}") from None


def log_level_number(settings: Settings) -> int:
    return logging.getLevelNamesMapping()[settings.log_level]


# ---------------------------------------------------------------------------
# GitHub App settings (M3.2)
# ---------------------------------------------------------------------------

# Client IDs look like `Iv23li…` (older Apps: `Iv1.…`). Not secret; checked for shape only.
_CLIENT_ID = re.compile(r"[A-Za-z0-9._-]{1,100}")
# A PEM RSA key is ~1.7 KB (2048 bits) to ~3.3 KB (4096). A larger file is the wrong file.
MAX_PRIVATE_KEY_FILE_BYTES = 64 * 1024
MIN_RSA_KEY_BITS = 2048


class PrivateKey:
    """The App's loaded RSA private key. Its `repr` and `str` never show the key."""

    __slots__ = ("_key",)

    def __init__(self, key: RSAPrivateKey) -> None:
        self._key = key

    def get(self) -> RSAPrivateKey:
        return self._key

    def __repr__(self) -> str:
        return "PrivateKey(<redacted>)"

    __str__ = __repr__


@dataclass(frozen=True)
class GitHubAppSettings:
    client_id: str
    private_key: PrivateKey = field(repr=False)


def load_github_app_settings(env: Mapping[str, str] | None = None) -> GitHubAppSettings:
    """Read the App's client ID and private key. Errors name the variable, never the value."""
    env = os.environ if env is None else env
    id_var, key_var = _env_name("github_app_client_id"), _env_name("github_app_private_key_path")

    missing = [name for name in (id_var, key_var) if not env.get(name, "").strip()]
    if missing:
        raise SettingsError(f"missing required environment variable(s): {', '.join(missing)}")

    client_id = env[id_var].strip()
    if not _CLIENT_ID.fullmatch(client_id):
        raise SettingsError(f"{id_var} doesn't look like a GitHub App client ID")

    return GitHubAppSettings(client_id=client_id, private_key=_load_private_key(env[key_var], key_var))


def _load_private_key(raw_path: str, var: str) -> PrivateKey:
    data = _read_small_file(raw_path, var, MAX_PRIVATE_KEY_FILE_BYTES, "a private key")
    try:
        key = load_pem_private_key(data, password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm):  # TypeError: an encrypted key
        # `from None`: the parser's message could quote part of the file.
        raise SettingsError(f"{var}: the file isn't an unencrypted PEM private key") from None
    if not isinstance(key, RSAPrivateKey):
        raise SettingsError(f"{var}: the key isn't an RSA key (GitHub App keys are RSA)")
    if key.key_size < MIN_RSA_KEY_BITS:
        raise SettingsError(f"{var}: the RSA key is shorter than {MIN_RSA_KEY_BITS} bits")
    return PrivateKey(key)
