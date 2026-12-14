"""AvivOps M3.2: GitHub App JWT and installation tokens. Offline (httpx.MockTransport)."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import UTC, datetime

import httpx
import jwt
import pytest
from conftest import TEST_CLIENT_ID

from avivops.github_auth import (
    JWT_BACKDATE_S,
    JWT_LIFETIME_S,
    TOKEN_REFRESH_MARGIN_S,
    GitHubAuthError,
    InstallationToken,
    InstallationTokenProvider,
    make_app_jwt,
)
from avivops.github_http import (
    GITHUB_API_VERSION,
    MAX_ATTEMPTS,
    GitHubError,
    GitHubUnavailable,
)
from avivops.logging import JsonFormatter

NOW = 1_800_000_000.0  # a fixed "now", in Unix seconds
INSTALLATION = 192455962
REPO = 555001
TOKEN = "ghs_test_token_value_never_logged_0123456789abcdef"


def no_sleep(seconds: float) -> None:
    """Retries in these tests never really wait."""


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Clock:
    def __init__(self, now: float = NOW) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeGitHub:
    """Answers the token endpoint; records each request. `responses` overrides the answers."""

    def __init__(self, clock: Clock, responses: list[httpx.Response] | None = None) -> None:
        self.clock = clock
        self.requests: list[httpx.Request] = []
        self.responses = responses
        self.lock = threading.Lock()

    def handler(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            self.requests.append(request)
            count = len(self.requests)
        if self.responses is not None:
            return self.responses.pop(0)
        time.sleep(0.01)  # widen the window for the concurrency test
        return httpx.Response(
            201,
            json={"token": f"{TOKEN}-{count}", "expires_at": _iso(self.clock() + 3600)},
            headers={"x-github-request-id": f"REQ:{count}"},
        )

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def github(clock: Clock) -> FakeGitHub:
    return FakeGitHub(clock)


@pytest.fixture
def provider(app_settings, github: FakeGitHub, clock: Clock) -> InstallationTokenProvider:
    return InstallationTokenProvider(app_settings, github.client(), clock=clock, sleep=no_sleep)


# ---------------------------------------------------------------------------
# The App JWT
# ---------------------------------------------------------------------------


def test_app_jwt_claims_and_signature(app_settings, rsa_key) -> None:
    token = make_app_jwt(app_settings, NOW)
    assert jwt.get_unverified_header(token)["alg"] == "RS256"
    claims = jwt.decode(
        token,
        rsa_key.public_key(),
        algorithms=["RS256"],
        options={"verify_exp": False, "verify_iat": False},
    )
    assert claims == {
        "iss": TEST_CLIENT_ID,
        "iat": int(NOW) - JWT_BACKDATE_S,
        "exp": int(NOW) + JWT_LIFETIME_S,
    }
    assert claims["exp"] - NOW <= 600  # GitHub's maximum: 10 minutes ahead


def test_app_jwt_does_not_verify_with_another_key(app_settings) -> None:
    from cryptography.hazmat.primitives.asymmetric import rsa

    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(
            make_app_jwt(app_settings, NOW),
            other.public_key(),
            algorithms=["RS256"],
            options={"verify_exp": False, "verify_iat": False},
        )


# ---------------------------------------------------------------------------
# The token request
# ---------------------------------------------------------------------------


def test_token_request_shape(provider, github: FakeGitHub, rsa_key) -> None:
    token = provider.get(INSTALLATION, REPO)
    assert token.token == f"{TOKEN}-1"
    assert token.expires_at == NOW + 3600

    (request,) = github.requests
    assert request.method == "POST"
    assert str(request.url) == f"https://api.github.com/app/installations/{INSTALLATION}/access_tokens"
    assert json.loads(request.content) == {"repository_ids": [REPO]}
    assert request.headers["Accept"] == "application/vnd.github+json"
    assert request.headers["X-GitHub-Api-Version"] == GITHUB_API_VERSION
    assert request.headers["User-Agent"] == "AvivOps"
    scheme, _, app_jwt = request.headers["Authorization"].partition(" ")
    assert scheme == "Bearer"
    claims = jwt.decode(
        app_jwt, rsa_key.public_key(), algorithms=["RS256"],
        options={"verify_exp": False, "verify_iat": False},
    )
    assert claims["iss"] == TEST_CLIENT_ID


def test_token_value_not_in_repr() -> None:
    token = InstallationToken(token=TOKEN, expires_at=NOW)
    assert TOKEN not in repr(token) and TOKEN not in str(token)


# ---------------------------------------------------------------------------
# The cache
# ---------------------------------------------------------------------------


def test_cached_token_is_reused(provider, github: FakeGitHub, clock: Clock) -> None:
    first = provider.get(INSTALLATION, REPO)
    clock.now += 3600 - TOKEN_REFRESH_MARGIN_S - 1  # just over 5 minutes left
    assert provider.get(INSTALLATION, REPO) is first
    assert len(github.requests) == 1


def test_token_renewed_when_little_time_left(provider, github: FakeGitHub, clock: Clock) -> None:
    first = provider.get(INSTALLATION, REPO)
    clock.now += 3600 - TOKEN_REFRESH_MARGIN_S  # exactly 5 minutes left: renew
    second = provider.get(INSTALLATION, REPO)
    assert second.token != first.token
    assert len(github.requests) == 2


def test_expired_token_is_renewed(provider, github: FakeGitHub, clock: Clock) -> None:
    provider.get(INSTALLATION, REPO)
    clock.now += 7200
    provider.get(INSTALLATION, REPO)
    assert len(github.requests) == 2


def test_each_repository_and_installation_gets_its_own_token(provider, github: FakeGitHub) -> None:
    a = provider.get(INSTALLATION, REPO)
    b = provider.get(INSTALLATION, REPO + 1)
    c = provider.get(INSTALLATION + 1, REPO)
    assert len({a.token, b.token, c.token}) == 3
    assert [json.loads(r.content)["repository_ids"] for r in github.requests] == [
        [REPO], [REPO + 1], [REPO],
    ]
    assert provider.get(INSTALLATION, REPO + 1) is b
    assert len(github.requests) == 3


def test_invalidate_forces_a_new_token(provider, github: FakeGitHub) -> None:
    first = provider.get(INSTALLATION, REPO)
    other = provider.get(INSTALLATION, REPO + 1)
    provider.invalidate(INSTALLATION, REPO)
    assert provider.get(INSTALLATION, REPO).token != first.token
    assert provider.get(INSTALLATION, REPO + 1) is other  # other entries untouched
    provider.invalidate(INSTALLATION + 99, REPO)  # unknown entry: no error
    assert len(github.requests) == 3


def test_concurrent_callers_cause_one_request(provider, github: FakeGitHub) -> None:
    results: list[str] = []
    barrier = threading.Barrier(8)

    def worker() -> None:
        barrier.wait()
        results.append(provider.get(INSTALLATION, REPO).token)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(github.requests) == 1
    assert len(results) == 8 and len(set(results)) == 1


@pytest.mark.parametrize("value", [0, -1, True, "123", 1.0])
def test_ids_must_be_positive_integers(provider, github: FakeGitHub, value) -> None:
    with pytest.raises(ValueError):
        provider.get(value, REPO)
    with pytest.raises(ValueError):
        provider.get(INSTALLATION, value)
    assert github.requests == []


# ---------------------------------------------------------------------------
# Failures
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [401, 403, 404, 422, 500, 200])
def test_failure_raises_without_body(app_settings, clock: Clock, status: int) -> None:
    body = {"message": f"leaked {TOKEN}"}  # must not be copied into the error
    attempts = MAX_ATTEMPTS if status == 500 else 1  # only the 5xx is retried
    fake = FakeGitHub(
        clock,
        [httpx.Response(status, json=body, headers={"x-github-request-id": "R1"}) for _ in range(attempts)],
    )
    provider = InstallationTokenProvider(app_settings, fake.client(), clock=clock, sleep=no_sleep)
    with pytest.raises(GitHubAuthError) as info:
        provider.get(INSTALLATION, REPO)
    assert info.value.status == status and info.value.request_id == "R1"
    assert str(status) in str(info.value) and TOKEN not in str(info.value)
    assert isinstance(info.value, GitHubError)
    assert len(fake.requests) == attempts


def test_token_request_retried_after_server_error(app_settings, clock: Clock) -> None:
    ok = httpx.Response(201, json={"token": TOKEN, "expires_at": _iso(NOW + 3600)})
    fake = FakeGitHub(clock, [httpx.Response(502), ok])
    waits: list[float] = []
    provider = InstallationTokenProvider(
        app_settings, fake.client(), clock=clock, sleep=waits.append, rng=lambda: 0.0
    )
    assert provider.get(INSTALLATION, REPO).token == TOKEN
    assert waits == [1.0]


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        json.dumps({"expires_at": "2027-01-15T08:00:00Z"}).encode(),
        json.dumps({"token": "", "expires_at": "2027-01-15T08:00:00Z"}).encode(),
        json.dumps({"token": TOKEN}).encode(),
        json.dumps({"token": TOKEN, "expires_at": "tomorrow"}).encode(),
        json.dumps({"token": TOKEN, "expires_at": "2027-01-15T08:00:00"}).encode(),  # no zone
        json.dumps({"token": 123, "expires_at": "2027-01-15T08:00:00Z"}).encode(),
    ],
    ids=["not-json", "list", "no-token", "empty-token", "no-expiry", "bad-expiry", "naive", "int"],
)
def test_malformed_201_raises(app_settings, clock: Clock, body: bytes) -> None:
    fake = FakeGitHub(clock, [httpx.Response(201, content=body)])
    provider = InstallationTokenProvider(app_settings, fake.client(), clock=clock, sleep=no_sleep)
    with pytest.raises(GitHubAuthError, match="malformed") as info:
        provider.get(INSTALLATION, REPO)
    assert TOKEN not in str(info.value)


def test_failed_request_is_not_cached(app_settings, clock: Clock) -> None:
    ok = httpx.Response(201, json={"token": TOKEN, "expires_at": _iso(NOW + 3600)})
    fake = FakeGitHub(clock, [httpx.Response(422), ok])
    provider = InstallationTokenProvider(app_settings, fake.client(), clock=clock, sleep=no_sleep)
    with pytest.raises(GitHubAuthError):
        provider.get(INSTALLATION, REPO)
    assert provider.get(INSTALLATION, REPO).token == TOKEN


def test_network_error_raises_auth_error(app_settings, clock: Clock) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    http = httpx.Client(transport=httpx.MockTransport(fail))
    provider = InstallationTokenProvider(app_settings, http, clock=clock, sleep=no_sleep)
    with pytest.raises(GitHubAuthError) as info:
        provider.get(INSTALLATION, REPO)
    assert info.value.status is None
    assert isinstance(info.value.__cause__, GitHubUnavailable)
    assert "ConnectError" in str(info.value.__cause__)


# ---------------------------------------------------------------------------
# Nothing secret in the logs
# ---------------------------------------------------------------------------


def test_logs_never_contain_token_jwt_or_key(
    app_settings, rsa_pem: bytes, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    jwts: list[str] = []
    responses = [
        httpx.Response(201, json={"token": TOKEN, "expires_at": _iso(NOW + 3600)}),
        httpx.Response(401, json={"message": "Bad credentials"}),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        jwts.append(request.headers["Authorization"].split(" ", 1)[1])
        return responses.pop(0)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    provider = InstallationTokenProvider(app_settings, http, clock=clock, sleep=no_sleep)
    # Attached directly: the `avivops` logger doesn't propagate once configure_logging ran.
    logger = logging.getLogger("avivops")
    with caplog.at_level(logging.DEBUG, logger="avivops"):
        logger.addHandler(caplog.handler)
        try:
            provider.get(INSTALLATION, REPO)
            provider.invalidate(INSTALLATION, REPO)
            with pytest.raises(GitHubAuthError):
                provider.get(INSTALLATION, REPO)
        finally:
            logger.removeHandler(caplog.handler)

    formatter = JsonFormatter()
    output = "\n".join(formatter.format(record) for record in caplog.records)
    assert "installation token created" in output and "rejected" in output
    key_lines = [line for line in rsa_pem.decode().splitlines() if "-----" not in line]
    for secret in [TOKEN, *jwts, *key_lines]:
        assert secret not in output
