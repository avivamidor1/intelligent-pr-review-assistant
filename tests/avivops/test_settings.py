"""AvivOps M2.1: settings from the environment. Offline."""

from __future__ import annotations

import pytest

from avivops.settings import (
    DEFAULT_DEDUPE_SIZE,
    DEFAULT_MAX_BODY_BYTES,
    SettingsError,
    load_settings,
)

SECRET = "test-secret-0123456789"


def _env(**overrides: str) -> dict[str, str]:
    env = {"AVIVOPS_WEBHOOK_SECRET": SECRET, "AVIVOPS_ALLOWED_ACCOUNT_IDS": "101, 202"}
    env.update(overrides)
    return env


def test_valid_settings_with_defaults() -> None:
    settings = load_settings(_env())
    assert settings.webhook_secret.get_secret_value() == SECRET
    assert settings.allowed_account_ids == frozenset({101, 202})
    assert settings.max_body_bytes == DEFAULT_MAX_BODY_BYTES
    assert settings.dedupe_size == DEFAULT_DEDUPE_SIZE
    assert settings.log_level == "INFO"


def test_optional_values_are_read() -> None:
    settings = load_settings(
        _env(AVIVOPS_MAX_BODY_BYTES="1024", AVIVOPS_DEDUPE_SIZE="5", AVIVOPS_LOG_LEVEL="debug")
    )
    assert (settings.max_body_bytes, settings.dedupe_size, settings.log_level) == (
        1024,
        5,
        "DEBUG",
    )


@pytest.mark.parametrize("raw", ["", " ", ",", " , "])
def test_empty_allowlist_means_nobody(raw: str) -> None:
    assert load_settings(_env(AVIVOPS_ALLOWED_ACCOUNT_IDS=raw)).allowed_account_ids == frozenset()


@pytest.mark.parametrize("name", ["AVIVOPS_WEBHOOK_SECRET", "AVIVOPS_ALLOWED_ACCOUNT_IDS"])
def test_required_variable_missing(name: str) -> None:
    env = _env()
    del env[name]
    with pytest.raises(SettingsError, match=name):
        load_settings(env)


@pytest.mark.parametrize("raw", ["abc", "12,x", "-5", "0", "1.5", "octocat"])
def test_bad_account_ids_fail(raw: str) -> None:
    with pytest.raises(SettingsError, match="AVIVOPS_ALLOWED_ACCOUNT_IDS"):
        load_settings(_env(AVIVOPS_ALLOWED_ACCOUNT_IDS=raw))


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("AVIVOPS_MAX_BODY_BYTES", "big"),
        ("AVIVOPS_MAX_BODY_BYTES", "0"),
        ("AVIVOPS_DEDUPE_SIZE", "-1"),
        ("AVIVOPS_LOG_LEVEL", "LOUD"),
    ],
)
def test_bad_optional_values_fail(name: str, raw: str) -> None:
    with pytest.raises(SettingsError, match=name):
        load_settings(_env(**{name: raw}))


def test_short_secret_fails_without_echoing_it() -> None:
    short = "tooshort-XYZ"
    with pytest.raises(SettingsError, match="AVIVOPS_WEBHOOK_SECRET") as info:
        load_settings(_env(AVIVOPS_WEBHOOK_SECRET=short))
    assert short not in str(info.value)
    assert info.value.__cause__ is None


def test_secret_never_in_repr() -> None:
    settings = load_settings(_env())
    assert SECRET not in repr(settings)
    assert SECRET not in str(settings)
    assert SECRET not in settings.model_dump_json()
