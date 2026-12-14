"""AvivOps M3.3a: the shared GitHub transport (retries, rate limits, errors). Offline."""

from __future__ import annotations

import logging
from collections.abc import Callable

import httpx
import pytest

from avivops.github_http import (
    MAX_ATTEMPTS,
    MAX_WAIT_S,
    SECONDARY_LIMIT_WAIT_S,
    GitHubAPIError,
    GitHubNotFound,
    GitHubRateLimited,
    GitHubUnauthorized,
    GitHubUnavailable,
    github_headers,
    new_http_client,
    send,
)
from avivops.logging import JsonFormatter

NOW = 1_800_000_000.0
URL = "https://api.github.com/repos/octo/sandbox/pulls/1"
TOKEN = "ghs_secret_token_for_transport_tests"
AUTH = {**github_headers(), "Authorization": f"Bearer {TOKEN}"}

Step = httpx.Response | Exception


class Script:
    """A fake GitHub that answers with the given steps in order, and records the requests."""

    def __init__(self, *steps: Step) -> None:
        self.steps = list(steps)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


class Run:
    """`send` against a script, with recorded waits and a fixed clock and jitter."""

    def __init__(self, *steps: Step) -> None:
        self.script = Script(*steps)
        self.waits: list[float] = []
        self.http = new_http_client(httpx.MockTransport(self.script))

    def __call__(self, method: str = "GET", url: str = URL, **kwargs) -> httpx.Response:
        return send(
            self.http,
            method,
            url,
            headers=AUTH,
            sleep=self.waits.append,
            clock=lambda: NOW,
            rng=lambda: 0.0,
            **kwargs,
        )

    @property
    def attempts(self) -> int:
        return len(self.script.requests)


def ok(status: int = 200, **kwargs) -> httpx.Response:
    return httpx.Response(status, json=kwargs.pop("json", {"ok": True}), **kwargs)


def error(status: int, message: str = "error", **headers: str) -> httpx.Response:
    return httpx.Response(status, json={"message": message}, headers=headers)


def connect_error() -> httpx.ConnectError:
    return httpx.ConnectError("connection refused")


def read_timeout() -> httpx.ReadTimeout:
    return httpx.ReadTimeout("read timed out")


# ---------------------------------------------------------------------------
# Success, headers, host check
# ---------------------------------------------------------------------------


def test_success_returns_response_and_sends_headers() -> None:
    run = Run(ok())
    assert run().json() == {"ok": True}
    (request,) = run.script.requests
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["Accept"] == "application/vnd.github+json"
    assert request.headers["X-GitHub-Api-Version"] == "2026-03-10"
    assert request.headers["User-Agent"] == "AvivOps"
    assert run.waits == []


@pytest.mark.parametrize(
    "url",
    [
        "http://api.github.com/repos/octo/sandbox",  # not HTTPS
        "https://evil.example.com/repos/octo/sandbox",
        "https://api.github.com.evil.example.com/x",
        "https://github.com/octo/sandbox",
        "https://uploads.github.com/x",
    ],
)
def test_refuses_any_host_but_api_github_com(url: str) -> None:
    run = Run(ok())
    with pytest.raises(GitHubAPIError, match="refused"):
        run(url=url)
    assert run.attempts == 0  # nothing was sent, so no token left the process


def test_redirect_followed_on_same_host() -> None:
    moved = "https://api.github.com/repositories/42/pulls/1"
    run = Run(httpx.Response(301, headers={"location": moved}), ok())
    assert run().status_code == 200
    assert [str(r.url) for r in run.script.requests] == [URL, moved]
    assert run.script.requests[1].headers["Authorization"] == f"Bearer {TOKEN}"


def test_redirect_to_another_host_drops_the_token() -> None:
    elsewhere = "https://objects.example.com/blob"
    run = Run(httpx.Response(302, headers={"location": elsewhere}), ok())
    assert run().status_code == 200
    second = run.script.requests[1]
    assert str(second.url) == elsewhere
    assert "Authorization" not in second.headers


# ---------------------------------------------------------------------------
# Errors that aren't retried
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (404, GitHubNotFound),
        (401, GitHubUnauthorized),
        (403, GitHubAPIError),  # a permission error, not a rate limit
        (400, GitHubAPIError),
        (409, GitHubAPIError),
        (422, GitHubAPIError),
        (501, GitHubAPIError),  # not in the retried 5xx set
    ],
)
def test_errors_without_retry(status: int, kind: type) -> None:
    run = Run(error(status, f"oops {TOKEN}", **{"x-github-request-id": "REQ1"}))
    with pytest.raises(kind) as info:
        run()
    err = info.value
    assert type(err) is kind
    assert (err.method, err.path, err.status, err.request_id) == (
        "GET", "/repos/octo/sandbox/pulls/1", status, "REQ1",
    )
    assert TOKEN not in str(err)
    assert run.attempts == 1 and run.waits == []


def test_too_many_redirects_is_an_api_error() -> None:
    loop = httpx.Response(302, headers={"location": URL})
    run = Run(*[loop] * 25)
    with pytest.raises(GitHubAPIError, match="TooManyRedirects"):
        run()


# ---------------------------------------------------------------------------
# 5xx and network errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_server_error_retried_then_succeeds(status: int) -> None:
    run = Run(error(status), error(status), ok())
    assert run().status_code == 200
    assert run.waits == [1.0, 2.0]


def test_server_error_gives_up_after_max_attempts() -> None:
    run = Run(*[error(503)] * MAX_ATTEMPTS)
    with pytest.raises(GitHubUnavailable) as info:
        run()
    assert info.value.status == 503
    assert run.attempts == MAX_ATTEMPTS
    assert run.waits == [1.0, 2.0, 4.0]


def test_backoff_has_jitter() -> None:
    script = Script(error(500), ok())
    waits: list[float] = []
    send(
        new_http_client(httpx.MockTransport(script)), "GET", URL, headers=AUTH,
        sleep=waits.append, clock=lambda: NOW, rng=lambda: 1.0,
    )
    assert waits == [1.5]


@pytest.mark.parametrize("make", [connect_error, read_timeout, lambda: httpx.RemoteProtocolError("x")])
def test_network_errors_retried_for_idempotent_calls(make: Callable[[], Exception]) -> None:
    run = Run(make(), ok())
    assert run().status_code == 200
    assert run.waits == [1.0]


def test_network_error_gives_up_after_max_attempts() -> None:
    run = Run(*[read_timeout() for _ in range(MAX_ATTEMPTS)])
    with pytest.raises(GitHubUnavailable, match="ReadTimeout") as info:
        run()
    assert info.value.status is None
    assert run.attempts == MAX_ATTEMPTS


# ---------------------------------------------------------------------------
# Non-idempotent calls (creating a comment)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "step",
    [error(500), error(502), read_timeout(), httpx.WriteTimeout("x"), httpx.RemoteProtocolError("x")],
    ids=["500", "502", "read-timeout", "write-timeout", "dropped"],
)
def test_post_not_retried_when_github_may_have_processed_it(step: Step) -> None:
    run = Run(step, ok(201))
    with pytest.raises(GitHubUnavailable):
        run("POST", json={"body": "x"}, idempotent=False)
    assert run.attempts == 1 and run.waits == []


@pytest.mark.parametrize(
    "step",
    [connect_error(), httpx.ConnectTimeout("x"), error(429), error(403, "You have exceeded a secondary rate limit.")],
    ids=["connect-error", "connect-timeout", "429", "secondary-limit"],
)
def test_post_retried_when_github_surely_did_not_process_it(step: Step) -> None:
    run = Run(step, ok(201))
    assert run("POST", json={"body": "x"}, idempotent=False).status_code == 201
    assert run.attempts == 2


# ---------------------------------------------------------------------------
# Rate limits
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [403, 429])
def test_retry_after_is_honoured(status: int) -> None:
    run = Run(error(status, "slow down", **{"retry-after": "7"}), ok())
    assert run().status_code == 200
    assert run.waits == [7.0]


def test_retry_after_wins_over_ratelimit_reset() -> None:
    headers = {"retry-after": "3", "x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW) + 50)}
    run = Run(error(403, "limited", **headers), ok())
    run()
    assert run.waits == [3.0]


def test_primary_limit_waits_until_reset() -> None:
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW) + 20)}
    run = Run(error(403, "API rate limit exceeded", **headers), ok())
    run()
    assert run.waits == [21.0]  # until the reset second, plus one


def test_primary_limit_reset_far_away_fails_without_waiting() -> None:
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW) + 2400)}
    run = Run(error(403, "API rate limit exceeded", **headers))
    with pytest.raises(GitHubRateLimited) as info:
        run()
    assert info.value.retry_after_s > MAX_WAIT_S
    assert run.waits == [] and run.attempts == 1


def test_retry_after_over_the_cap_fails_without_waiting() -> None:
    run = Run(error(429, "slow down", **{"retry-after": "61"}))
    with pytest.raises(GitHubRateLimited):
        run()
    assert run.waits == []


def test_secondary_limit_without_headers_waits_one_minute_then_gives_up() -> None:
    message = "You have exceeded a secondary rate limit. Please wait a few minutes."
    run = Run(error(403, message), ok())
    run()
    assert run.waits == [SECONDARY_LIMIT_WAIT_S]

    # A second hit within the same call would need 2 minutes: over the cap, so it fails.
    run = Run(error(403, message), error(403, message), ok())
    with pytest.raises(GitHubRateLimited) as info:
        run()
    assert info.value.retry_after_s == 2 * SECONDARY_LIMIT_WAIT_S
    assert run.waits == [SECONDARY_LIMIT_WAIT_S] and run.attempts == 2


def test_bare_429_counts_as_secondary_limit() -> None:
    run = Run(httpx.Response(429), ok())
    run()
    assert run.waits == [SECONDARY_LIMIT_WAIT_S]


def test_rate_limited_on_every_attempt_gives_up() -> None:
    run = Run(*[error(429, "x", **{"retry-after": "1"}) for _ in range(MAX_ATTEMPTS)])
    with pytest.raises(GitHubRateLimited):
        run()
    assert run.attempts == MAX_ATTEMPTS and run.waits == [1.0] * (MAX_ATTEMPTS - 1)


def test_unparseable_rate_limit_headers_fall_back() -> None:
    run = Run(error(429, "x", **{"retry-after": "soon"}), ok())
    run()
    assert run.waits == [SECONDARY_LIMIT_WAIT_S]


# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------


def test_logs_carry_metadata_but_no_token_or_body(caplog: pytest.LogCaptureFixture) -> None:
    secret_body = f"body text {TOKEN}"
    run = Run(error(503, secret_body), error(429, secret_body, **{"retry-after": "2"}), ok())
    logger = logging.getLogger("avivops")
    with caplog.at_level(logging.DEBUG, logger="avivops"):
        logger.addHandler(caplog.handler)
        try:
            run()
        finally:
            logger.removeHandler(caplog.handler)

    # A record can arrive twice (propagation + the handler above), depending on test order.
    records = list(dict.fromkeys(caplog.records))
    lines = [JsonFormatter().format(record) for record in records]
    output = "\n".join(lines)
    assert TOKEN not in output and "body text" not in output
    retries = [r for r in records if r.getMessage() == "github request retry"]
    assert [(r.attempt, r.wait_s, r.reason) for r in retries] == [
        (1, 1.0, "server_error"),
        (2, 2.0, "rate_limited"),
    ]
    assert all(r.path == "/repos/octo/sandbox/pulls/1" for r in records)


# ---------------------------------------------------------------------------
# Streaming (M3.3b)
# ---------------------------------------------------------------------------


class Chunks(httpx.SyncByteStream):
    def __init__(self, count: int) -> None:
        self.count = count
        self.served = 0

    def __iter__(self):
        for _ in range(self.count):
            self.served += 1
            yield b"abc"


def test_stream_returns_open_success_response() -> None:
    body = Chunks(100)
    run = Run(httpx.Response(200, stream=body))
    response = run(stream=True)
    try:
        assert body.served == 0  # nothing read yet: the caller decides how much
        assert next(response.iter_bytes()) == b"abc"
        assert body.served == 1
    finally:
        response.close()


def test_stream_error_bodies_are_read_and_classified() -> None:
    message = "You have exceeded a secondary rate limit."
    run = Run(error(403, message), error(404), httpx.Response(200, content=b"x"))
    with pytest.raises(GitHubNotFound):
        run(stream=True)
    assert run.waits == [SECONDARY_LIMIT_WAIT_S]  # the 403 body was read to see the message
