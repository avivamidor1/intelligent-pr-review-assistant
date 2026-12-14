"""Service settings from environment variables, validated at startup (M2.1).

Design: docs/avivops/phase-1/06-m2-plan.md ("Settings"). A missing or invalid value stops the
process at startup (architecture §8, "fail fast"), with an error that names the variable but
never repeats its value, since that value may be the secret.

Deny by default: `AVIVOPS_ALLOWED_ACCOUNT_IDS` must be set, so a deploy that forgets it fails
visibly, but it may be empty, and an empty list lets no account through (architecture D2).

The GitHub App's own settings (M3.2, docs/avivops/phase-1/07-m3-plan.md) are a separate
`GitHubAppSettings`, loaded only where GitHub is called: the client ID (the JWT issuer, as
GitHub recommends) and the path of the App's private key. The key file is read and parsed at
load time, so a wrong file stops the process at startup, not at the first review.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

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
    path = Path(raw_path.strip()).expanduser()
    try:
        if not path.is_file():
            raise SettingsError(f"{var}: no file at the given path")
        if path.stat().st_size > MAX_PRIVATE_KEY_FILE_BYTES:
            raise SettingsError(f"{var}: the file is too large to be a private key")
        data = path.read_bytes()
    except OSError:
        raise SettingsError(f"{var}: the file can't be read") from None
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
