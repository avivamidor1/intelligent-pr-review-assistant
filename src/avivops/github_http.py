"""The shared GitHub REST transport (M3.3a): headers, timeouts, retries, rate limits, errors.

Design: docs/avivops/phase-1/07-m3-plan.md ("Retries, rate limits and errors"), revised in the
M3.3a Step C against GitHub's docs ("Rate limits for the REST API", "Best practices"):

- 2xx → returned. Redirects are followed (GitHub: a 301/302/307 isn't an error, e.g. after a
  repository rename); httpx drops `Authorization` when a redirect leaves the host.
- 429, or a 403 that is a rate limit → wait and retry, in GitHub's order: `retry-after`
  seconds; else, with `x-ratelimit-remaining: 0`, until `x-ratelimit-reset`; else (a
  secondary limit without headers) one minute, doubling on each further hit. A wait over
  `MAX_WAIT_S` fails at once with `GitHubRateLimited`: a worker is never blocked for long, and
  GitHub never sees an early retry (it may ban integrations that keep calling while limited).
- 500/502/503/504 and network errors → exponential backoff with jitter.
- 404 → `GitHubNotFound`; 401 → `GitHubUnauthorized` (the client renews the token once);
  any other 4xx (including a 403 that isn't a rate limit) → `GitHubAPIError`, no retry.
- A non-idempotent call (creating a comment) is retried only when GitHub surely didn't
  process it: a connection that never opened, or a rate-limit rejection. Never after a 5xx
  or a read timeout, where a retry could post the comment twice.

With `stream=True` a 2xx response is returned still open, so the caller can read a bounded
prefix and close it (`get_file_text`, M3.3b); an error response is read (it's small) and
classified as usual. The retry rules are the same.

Requests go to `api.github.com` over HTTPS only, so a token can't be sent anywhere else, even
from a `Link` header. Errors and logs carry method, path, status and GitHub's request ID;
never headers (the token) or bodies.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from avivops.logging import get_logger

GITHUB_API_URL = "https://api.github.com"
GITHUB_API_HOST = "api.github.com"
# The current REST API version (docs.github.com, "API versions"). Without the header GitHub
# answers with the older 2022-11-28.
GITHUB_API_VERSION = "2026-03-10"
USER_AGENT = "AvivOps"

# httpx applies a timeout to each phase of a request, not to the whole request. GitHub itself
# stops a request after 10 s of processing, so 30 s of read time is generous.
CONNECT_TIMEOUT_S = 5.0
READ_TIMEOUT_S = 30.0
TIMEOUT = httpx.Timeout(READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S)

MAX_ATTEMPTS = 4
MAX_WAIT_S = 60.0  # never one wait longer than this; a longer required wait fails at once
BACKOFF_BASE_S = 1.0  # 1, 2, 4 s ...
BACKOFF_JITTER_S = 0.5
SECONDARY_LIMIT_WAIT_S = 60.0  # GitHub: "wait for at least one minute"
RETRY_STATUSES = frozenset({500, 502, 503, 504})

log = get_logger("github")

Sleep = Callable[[float], None]
Clock = Callable[[], float]
Random = Callable[[], float]


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class GitHubError(Exception):
    """A GitHub call failed. Carries metadata only: never a token, header or body."""

    def __init__(
        self,
        message: str,
        *,
        method: str | None = None,
        path: str | None = None,
        status: int | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.method = method
        self.path = path
        self.status = status
        self.request_id = request_id


class GitHubNotFound(GitHubError):
    """404: the resource doesn't exist, or the token can't see it."""


class GitHubUnauthorized(GitHubError):
    """401: the token was rejected (expired, revoked, App reinstalled)."""


class GitHubRateLimited(GitHubError):
    """Rate limited, and the wait GitHub asks for is longer than we wait, or retries ran out."""

    def __init__(self, message: str, *, retry_after_s: float, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.retry_after_s = retry_after_s


class GitHubUnavailable(GitHubError):
    """5xx or a network failure, after the last allowed attempt."""


class GitHubAPIError(GitHubError):
    """Any other failure a retry can't fix (most 4xx, an unexpected response, a bad URL)."""


# ---------------------------------------------------------------------------
# The client and the headers
# ---------------------------------------------------------------------------


def github_headers() -> dict[str, str]:
    """The headers every GitHub REST call sends (authorization is added per call)."""
    return {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
        "User-Agent": USER_AGENT,
    }


def new_http_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """The HTTP client for GitHub. `transport` is for tests (httpx.MockTransport)."""
    return httpx.Client(transport=transport, timeout=TIMEOUT, follow_redirects=True)


def require_github_url(method: str, url: str) -> httpx.URL:
    """The URL, if it's HTTPS on api.github.com; otherwise refuse to send anything there."""
    parsed = httpx.URL(url)
    if parsed.scheme != "https" or parsed.host != GITHUB_API_HOST:
        raise GitHubAPIError(
            f"{method} refused: not an https://{GITHUB_API_HOST} URL (host {parsed.host!r})",
            method=method,
            path=parsed.path,
        )
    return parsed


# ---------------------------------------------------------------------------
# One call, with retries
# ---------------------------------------------------------------------------


def send(
    http: httpx.Client,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str],
    params: Mapping[str, Any] | None = None,
    json: Any = None,
    idempotent: bool = True,
    stream: bool = False,
    sleep: Sleep = time.sleep,
    clock: Clock = time.time,
    rng: Random = random.random,
) -> httpx.Response:
    """Send one GitHub request with the retry policy above. Returns a 2xx response or raises.

    With `stream=True` the 2xx response is open: the caller must close it.
    """
    path = require_github_url(method, url).path
    secondary_hits = 0

    for attempt in range(1, MAX_ATTEMPTS + 1):
        last = attempt == MAX_ATTEMPTS
        fields: dict[str, Any] = {"method": method, "path": path, "attempt": attempt}
        started = time.monotonic()
        try:
            request = http.build_request(method, url, headers=dict(headers), params=params, json=json)
            response = http.send(request, stream=stream)
            if stream and response.status_code >= 300:
                try:
                    response.read()  # an error body is small; needed to classify a 403
                finally:
                    response.close()
        except httpx.TransportError as exc:
            reason = type(exc).__name__
            # A connection that never opened means GitHub never saw the request.
            unsent = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
            if last or not (idempotent or unsent):
                log.warning("github request failed", extra={**fields, "reason": reason})
                raise GitHubUnavailable(
                    f"{method} {path}: {reason}", method=method, path=path
                ) from exc
            _retry(sleep, _backoff(attempt, rng), fields, reason)
            continue
        except httpx.RequestError as exc:  # e.g. too many redirects: a retry won't help
            raise GitHubAPIError(
                f"{method} {path}: {type(exc).__name__}", method=method, path=path
            ) from exc

        status = response.status_code
        request_id = response.headers.get("x-github-request-id")
        meta = {"method": method, "path": path, "status": status, "request_id": request_id}
        log.debug(
            "github request",
            extra={
                **fields,
                "status": status,
                "github_request_id": request_id,
                "duration_ms": round((time.monotonic() - started) * 1000),
            },
        )
        if status < 300:
            return response

        limit = _rate_limit(response, clock)
        if limit is not None:
            wait, secondary = limit
            if secondary:
                secondary_hits += 1
                wait = SECONDARY_LIMIT_WAIT_S * 2 ** (secondary_hits - 1)
            if wait > MAX_WAIT_S or last:
                log.warning(
                    "github rate limited",
                    extra={**fields, "status": status, "github_request_id": request_id, "wait_s": round(wait, 1)},
                )
                raise GitHubRateLimited(
                    f"{method} {path}: rate limited (HTTP {status}), retry after {wait:.0f} s",
                    retry_after_s=wait,
                    **meta,
                )
            _retry(sleep, wait, {**fields, "status": status, "github_request_id": request_id}, "rate_limited")
            continue

        if status in RETRY_STATUSES:
            if last or not idempotent:
                raise GitHubUnavailable(f"{method} {path}: HTTP {status}", **meta)
            _retry(sleep, _backoff(attempt, rng), {**fields, "status": status, "github_request_id": request_id}, "server_error")
            continue

        if status == 404:
            raise GitHubNotFound(f"{method} {path}: HTTP 404", **meta)
        if status == 401:
            raise GitHubUnauthorized(f"{method} {path}: HTTP 401", **meta)
        raise GitHubAPIError(f"{method} {path}: HTTP {status}", **meta)

    raise AssertionError("unreachable: the loop returns or raises")  # pragma: no cover


def _retry(sleep: Sleep, wait: float, fields: Mapping[str, Any], reason: str) -> None:
    log.warning("github request retry", extra={**fields, "wait_s": round(wait, 2), "reason": reason})
    sleep(wait)


def _backoff(attempt: int, rng: Random) -> float:
    return BACKOFF_BASE_S * 2 ** (attempt - 1) + rng() * BACKOFF_JITTER_S


def _rate_limit(response: httpx.Response, clock: Clock) -> tuple[float, bool] | None:
    """(seconds to wait, is it a header-less secondary limit) for a rate-limit answer, else None.

    429 is always a rate limit. A 403 is one only with `retry-after`, with
    `x-ratelimit-remaining: 0`, or with GitHub's "secondary rate limit" message; any other 403
    is a permission error.
    """
    if response.status_code not in (403, 429):
        return None
    headers = response.headers
    retry_after = _int(headers.get("retry-after"))
    if retry_after is not None:
        return float(max(retry_after, 0)), False
    if headers.get("x-ratelimit-remaining") == "0":
        reset = _int(headers.get("x-ratelimit-reset"))
        if reset is not None:
            return max(reset - clock(), 0.0) + 1.0, False  # +1 s: the reset second itself
        return SECONDARY_LIMIT_WAIT_S, False
    if response.status_code == 429 or "secondary rate limit" in _message(response).lower():
        return SECONDARY_LIMIT_WAIT_S, True
    return None


def _int(value: str | None) -> int | None:
    if value is None:
        return None
    value = value.strip()
    return int(value) if value.isdigit() else None


def _message(response: httpx.Response) -> str:
    """GitHub's error `message`, read only to classify the response (never logged)."""
    try:
        body = response.json()
    except ValueError:
        return ""
    message = body.get("message") if isinstance(body, dict) else None
    return message if isinstance(message, str) else ""
