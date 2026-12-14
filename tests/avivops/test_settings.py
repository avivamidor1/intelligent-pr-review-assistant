"""AvivOps M2.1 / M3.2: service and GitHub App settings from the environment. Offline."""

from __future__ import annotations

import pytest
from conftest import TEST_CLIENT_ID
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from avivops.settings import (
    DEFAULT_DEDUPE_SIZE,
    DEFAULT_DRAIN_TIMEOUT_S,
    DEFAULT_JOB_TIMEOUT_S,
    DEFAULT_MAX_BODY_BYTES,
    DEFAULT_QUEUE_SIZE,
    DEFAULT_WORKERS,
    MAX_PRIVATE_KEY_FILE_BYTES,
    MAX_SECRET_FILE_BYTES,
    SettingsError,
    load_github_app_settings,
    load_settings,
    secret_from_env,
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


def test_queue_settings_defaults() -> None:
    settings = load_settings(_env())
    assert (settings.workers, settings.queue_size) == (DEFAULT_WORKERS, DEFAULT_QUEUE_SIZE)
    assert (settings.job_timeout_s, settings.drain_timeout_s) == (
        DEFAULT_JOB_TIMEOUT_S,
        DEFAULT_DRAIN_TIMEOUT_S,
    )
    assert (DEFAULT_WORKERS, DEFAULT_QUEUE_SIZE, DEFAULT_JOB_TIMEOUT_S, DEFAULT_DRAIN_TIMEOUT_S) == (
        2,
        20,
        600,
        90,
    )


@pytest.mark.parametrize(
    ("name", "raw", "field", "value"),
    [
        ("AVIVOPS_WORKERS", "1", "workers", 1),
        ("AVIVOPS_WORKERS", "8", "workers", 8),
        ("AVIVOPS_QUEUE_SIZE", "1000", "queue_size", 1000),
        ("AVIVOPS_JOB_TIMEOUT_S", "60", "job_timeout_s", 60),
        ("AVIVOPS_JOB_TIMEOUT_S", " 3600 ", "job_timeout_s", 3600),
        ("AVIVOPS_DRAIN_TIMEOUT_S", "0", "drain_timeout_s", 0),  # 0: don't wait at all
        ("AVIVOPS_DRAIN_TIMEOUT_S", "600", "drain_timeout_s", 600),
    ],
)
def test_queue_settings_in_range(name: str, raw: str, field: str, value: int) -> None:
    assert getattr(load_settings(_env(**{name: raw})), field) == value


@pytest.mark.parametrize(
    ("name", "raw", "shown"),
    [
        ("AVIVOPS_WORKERS", "0", "1–8"),
        ("AVIVOPS_WORKERS", "9", "1–8"),
        ("AVIVOPS_QUEUE_SIZE", "1001", "1–1000"),
        ("AVIVOPS_JOB_TIMEOUT_S", "59", "60–3600"),
        ("AVIVOPS_DRAIN_TIMEOUT_S", "601", "0–600"),
    ],
)
def test_queue_settings_out_of_range_name_the_range(name: str, raw: str, shown: str) -> None:
    with pytest.raises(SettingsError, match=name) as info:
        load_settings(_env(**{name: raw}))
    assert shown in str(info.value)


@pytest.mark.parametrize(
    "name", ["AVIVOPS_WORKERS", "AVIVOPS_QUEUE_SIZE", "AVIVOPS_JOB_TIMEOUT_S", "AVIVOPS_DRAIN_TIMEOUT_S"]
)
@pytest.mark.parametrize("raw", ["two", "-1", "1.5"])
def test_queue_settings_must_be_whole_numbers(name: str, raw: str) -> None:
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


# ---------------------------------------------------------------------------
# Secrets from files (M6.1)
# ---------------------------------------------------------------------------

SECRET_VAR = "AVIVOPS_WEBHOOK_SECRET"
SECRET_FILE_VAR = "AVIVOPS_WEBHOOK_SECRET_FILE"


def _file_env(path, **overrides: str) -> dict[str, str]:
    env = {SECRET_FILE_VAR: str(path), "AVIVOPS_ALLOWED_ACCOUNT_IDS": "101"}
    env.update(overrides)
    return env


@pytest.mark.parametrize("content", [SECRET, SECRET + "\n", f"  {SECRET}\r\n"])
def test_webhook_secret_from_a_file_is_stripped(tmp_path, content: str) -> None:
    path = tmp_path / "webhook-secret"
    path.write_text(content)
    assert load_settings(_file_env(path)).webhook_secret.get_secret_value() == SECRET


def test_webhook_secret_file_path_expands_home(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "secret").write_text(SECRET)
    assert load_settings(_file_env("~/secret")).webhook_secret.get_secret_value() == SECRET


def test_value_and_file_together_fail(tmp_path) -> None:
    path = tmp_path / "webhook-secret"
    path.write_text(SECRET)
    with pytest.raises(SettingsError, match=f"only one of {SECRET_VAR} and {SECRET_FILE_VAR}") as info:
        load_settings(_file_env(path, **{SECRET_VAR: "other-secret-0123456789"}))
    assert "other-secret" not in str(info.value)


def test_blank_value_with_a_file_uses_the_file(tmp_path) -> None:
    """A blank `AVIVOPS_WEBHOOK_SECRET=` (as in .env.example) doesn't conflict with the file."""
    path = tmp_path / "webhook-secret"
    path.write_text(SECRET)
    settings = load_settings(_file_env(path, **{SECRET_VAR: "  "}))
    assert settings.webhook_secret.get_secret_value() == SECRET


def test_blank_file_variable_falls_back_to_the_value() -> None:
    settings = load_settings(_env(**{SECRET_FILE_VAR: " "}))
    assert settings.webhook_secret.get_secret_value() == SECRET


def test_neither_value_nor_file_is_missing() -> None:
    env = _env()
    del env[SECRET_VAR]
    with pytest.raises(SettingsError, match=f"missing.*{SECRET_VAR} \\(or {SECRET_FILE_VAR}\\)"):
        load_settings(env)


def test_short_secret_from_a_file_fails_without_echoing_it(tmp_path) -> None:
    path = tmp_path / "webhook-secret"
    path.write_text("tooshort-XYZ\n")
    with pytest.raises(SettingsError, match=SECRET_VAR) as info:
        load_settings(_file_env(path))
    assert "tooshort" not in str(info.value)


def _directory(tmp_path):
    return tmp_path


def _missing(tmp_path):
    return tmp_path / "nope"


def _empty(tmp_path):
    (tmp_path / "f").write_text(" \n\n")
    return tmp_path / "f"


def _too_large(tmp_path):
    (tmp_path / "f").write_text("s3cr3t-x" * (MAX_SECRET_FILE_BYTES // 8 + 1))
    return tmp_path / "f"


def _not_utf8(tmp_path):
    (tmp_path / "f").write_bytes(b"s3cr3t-x\xff\xfe0123456789")
    return tmp_path / "f"


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (_missing, "no file at the given path"),
        (_directory, "no file at the given path"),
        (_empty, "the file is empty"),
        (_too_large, "too large to be a secret"),
        (_not_utf8, "isn't UTF-8 text"),
    ],
)
def test_bad_secret_file_names_the_variable_not_the_content(tmp_path, make, message: str) -> None:
    with pytest.raises(SettingsError, match=f"{SECRET_FILE_VAR}: .*{message}") as info:
        load_settings(_file_env(make(tmp_path)))
    assert "s3cr3t" not in str(info.value)
    assert info.value.__cause__ is None


def test_unreadable_secret_file(tmp_path) -> None:
    path = tmp_path / "webhook-secret"
    path.write_text(SECRET)
    path.chmod(0)
    try:
        if path.read_bytes() is not None:  # running as root: permissions don't apply
            pytest.skip("file permissions aren't enforced for this user")
    except PermissionError:
        pass
    try:
        with pytest.raises(SettingsError, match=f"{SECRET_FILE_VAR}: the file can't be read"):
            load_settings(_file_env(path))
    finally:
        path.chmod(0o600)


def test_secret_from_env_unset_is_none() -> None:
    assert secret_from_env({}, "ANY_SECRET") is None


# ---------------------------------------------------------------------------
# GitHub App settings (M3.2)
# ---------------------------------------------------------------------------

ID_VAR = "AVIVOPS_GITHUB_APP_CLIENT_ID"
KEY_VAR = "AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH"


def _app_env(key_path, **overrides: str) -> dict[str, str]:
    env = {ID_VAR: TEST_CLIENT_ID, KEY_VAR: str(key_path)}
    env.update(overrides)
    return env


def _write(tmp_path, data: bytes, name: str = "app.pem"):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_github_app_settings_load(tmp_path, rsa_pem: bytes) -> None:
    app = load_github_app_settings(_app_env(_write(tmp_path, rsa_pem)))
    assert app.client_id == TEST_CLIENT_ID
    assert isinstance(app.private_key.get(), RSAPrivateKey)


def test_github_app_key_path_expands_home(tmp_path, rsa_pem: bytes, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    _write(tmp_path, rsa_pem)
    app = load_github_app_settings(_app_env("~/app.pem"))
    assert isinstance(app.private_key.get(), RSAPrivateKey)


def test_github_app_pkcs8_key_loads(tmp_path, rsa_key) -> None:
    pem = rsa_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    assert load_github_app_settings(_app_env(_write(tmp_path, pem))).client_id == TEST_CLIENT_ID


@pytest.mark.parametrize("name", [ID_VAR, KEY_VAR])
@pytest.mark.parametrize("missing", ["delete", "blank"])
def test_github_app_variable_missing(tmp_path, rsa_pem: bytes, name: str, missing: str) -> None:
    env = _app_env(_write(tmp_path, rsa_pem))
    if missing == "delete":
        del env[name]
    else:
        env[name] = "  "
    with pytest.raises(SettingsError, match=name):
        load_github_app_settings(env)


@pytest.mark.parametrize("raw", ["Iv23 li", "Iv23li/abc", "x" * 101, "Iv23li\n"])
def test_github_app_bad_client_id(tmp_path, rsa_pem: bytes, raw: str) -> None:
    # A trailing newline is stripped like other whitespace, so it must still pass.
    env = _app_env(_write(tmp_path, rsa_pem), **{ID_VAR: raw})
    if raw.strip() == "Iv23li":
        assert load_github_app_settings(env).client_id == "Iv23li"
        return
    with pytest.raises(SettingsError, match=ID_VAR):
        load_github_app_settings(env)


def _ec_pem() -> bytes:
    return ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _small_rsa_pem() -> bytes:
    return rsa.generate_private_key(public_exponent=65537, key_size=1024).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _encrypted_pem(rsa_key) -> bytes:
    return rsa_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(b"passphrase"),
    )


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda key: b"not a key at all", "isn't an unencrypted PEM private key"),
        (lambda key: b"", "isn't an unencrypted PEM private key"),
        (_encrypted_pem, "isn't an unencrypted PEM private key"),
        (lambda key: _ec_pem(), "isn't an RSA key"),
        (lambda key: _small_rsa_pem(), "shorter than 2048 bits"),
        (lambda key: b"x" * (MAX_PRIVATE_KEY_FILE_BYTES + 1), "too large"),
    ],
    ids=["garbage", "empty", "encrypted", "ec", "rsa-1024", "too-large"],
)
def test_github_app_bad_key_file(tmp_path, rsa_key, make, message: str) -> None:
    with pytest.raises(SettingsError, match=KEY_VAR) as info:
        load_github_app_settings(_app_env(_write(tmp_path, make(rsa_key))))
    assert message in str(info.value)
    # No chained parser error is shown with it (its message could quote the file).
    error = info.value
    assert error.__cause__ is None
    assert error.__context__ is None or error.__suppress_context__


def test_github_app_key_file_missing(tmp_path) -> None:
    with pytest.raises(SettingsError, match=KEY_VAR):
        load_github_app_settings(_app_env(tmp_path / "nope.pem"))


def test_github_app_key_path_is_a_directory(tmp_path) -> None:
    with pytest.raises(SettingsError, match=KEY_VAR):
        load_github_app_settings(_app_env(tmp_path))


def test_github_app_key_never_shown(tmp_path, rsa_pem: bytes) -> None:
    app = load_github_app_settings(_app_env(_write(tmp_path, rsa_pem)))
    body = rsa_pem.decode().splitlines()[1]  # a line of the key's base64 body
    for text in (repr(app), str(app), repr(app.private_key), str(app.private_key)):
        assert "BEGIN" not in text and body not in text
    assert "<redacted>" in repr(app.private_key)
