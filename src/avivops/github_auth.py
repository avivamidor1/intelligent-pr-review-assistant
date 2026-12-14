"""GitHub App authentication (M3.2): the App JWT and cached installation tokens.

Design: docs/avivops/phase-1/07-m3-plan.md ("Installation tokens"). Two steps, per GitHub's
docs:
1. The App proves who it is with a JWT signed RS256 with its private key, issued by its
   client ID (GitHub's recommendation), valid at most 10 minutes. It's used for one thing:
   asking for installation tokens.
2. An installation token (valid 1 hour) authenticates the API calls of one review. Each is
   scoped to the job's single repository (`repository_ids`), so a token minted for repo A
   can't touch repo B in the same installation.

Tokens live only in memory (D4), cached per (installation, repository), and are renewed
when less than `TOKEN_REFRESH_MARGIN_S` remain, so one never expires in the middle of a job.

Never logged or put in an error message: the JWT, a token, the private key. Token objects
hide their value in `repr`. GitHub's token format changes over time (a longer format is being
rolled out since April 2026), so nothing here assumes a token's length or prefix.

The token request goes through the shared transport (`github_http.send`, M3.3a), so it gets
the same retries and rate-limit handling as every other call. Any failure becomes a
`GitHubAuthError` (a `GitHubError`), with the transport's error as its cause.
"""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx
import jwt

from avivops.github_http import (
    GITHUB_API_URL,
    Clock,
    GitHubError,
    Random,
    Sleep,
    github_headers,
    send,
)
from avivops.logging import get_logger
from avivops.settings import GitHubAppSettings

# The JWT: `iat` in the past absorbs a clock that runs ahead of GitHub's; `exp` stays under
# GitHub's 10-minute maximum for the same reason.
JWT_BACKDATE_S = 60
JWT_LIFETIME_S = 9 * 60
# Renew a cached installation token when less than this remains of its hour.
TOKEN_REFRESH_MARGIN_S = 5 * 60

log = get_logger("github_auth")


class GitHubAuthError(GitHubError):
    """An installation token couldn't be obtained. Carries no token, JWT or response body."""


def make_app_jwt(app: GitHubAppSettings, now: float) -> str:
    """The App's JWT at time `now` (Unix seconds): RS256, issued by the client ID."""
    issued = int(now)
    claims = {
        "iat": issued - JWT_BACKDATE_S,
        "exp": issued + JWT_LIFETIME_S,
        "iss": app.client_id,
    }
    return jwt.encode(claims, app.private_key.get(), algorithm="RS256")


@dataclass(frozen=True)
class InstallationToken:
    token: str = field(repr=False)
    expires_at: float  # Unix seconds


class InstallationTokenProvider:
    """Installation tokens for (installation, repository) pairs, cached and thread-safe.

    One lock covers the cache and the token request, so threads asking at the same time
    cause a single request. A slow request briefly holds up other repositories' callers;
    with a few workers and bounded timeouts, that's acceptable in Phase 1.
    """

    def __init__(
        self,
        app: GitHubAppSettings,
        http: httpx.Client,
        *,
        clock: Clock = time.time,
        sleep: Sleep = time.sleep,
        rng: Random = random.random,
    ) -> None:
        self._app = app
        self._http = http
        self._clock = clock
        self._sleep = sleep
        self._rng = rng
        self._lock = threading.Lock()
        self._cache: dict[tuple[int, int], InstallationToken] = {}

    def get(self, installation_id: int, repository_id: int) -> InstallationToken:
        _check_id("installation_id", installation_id)
        _check_id("repository_id", repository_id)
        key = (installation_id, repository_id)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and cached.expires_at - self._clock() > TOKEN_REFRESH_MARGIN_S:
                return cached
            token = self._request(installation_id, repository_id)
            self._cache[key] = token
            return token

    def invalidate(self, installation_id: int, repository_id: int) -> None:
        """Forget a token (e.g. after a 401), so the next `get` requests a new one."""
        with self._lock:
            self._cache.pop((installation_id, repository_id), None)

    def _request(self, installation_id: int, repository_id: int) -> InstallationToken:
        url = f"{GITHUB_API_URL}/app/installations/{installation_id}/access_tokens"
        headers = github_headers()
        headers["Authorization"] = f"Bearer {make_app_jwt(self._app, self._clock())}"
        fields = {"installation_id": installation_id, "repo_id": repository_id}
        try:
            response = send(
                self._http,
                "POST",
                url,
                headers=headers,
                json={"repository_ids": [repository_id]},
                idempotent=True,  # a repeated request just mints another token
                sleep=self._sleep,
                clock=self._clock,
                rng=self._rng,
            )
        except GitHubError as exc:
            log.warning(
                "installation token request rejected",
                extra={**fields, "status": exc.status, "github_request_id": exc.request_id},
            )
            detail = f"HTTP {exc.status}" if exc.status else type(exc).__name__
            raise GitHubAuthError(
                f"installation token request failed: {detail}",
                method="POST",
                path=exc.path,
                status=exc.status,
                request_id=exc.request_id,
            ) from exc

        request_id = response.headers.get("x-github-request-id")
        if response.status_code != 201:
            log.warning(
                "installation token request rejected",
                extra={**fields, "status": response.status_code, "github_request_id": request_id},
            )
            raise GitHubAuthError(
                f"installation token request failed: HTTP {response.status_code}",
                status=response.status_code,
                request_id=request_id,
            )

        token = _parse_token(response)
        if token is None:
            log.warning(
                "installation token response malformed",
                extra={**fields, "github_request_id": request_id},
            )
            raise GitHubAuthError(
                "installation token response malformed", status=201, request_id=request_id
            )
        log.info(
            "installation token created",
            extra={**fields, "github_request_id": request_id, "expires_at": _iso(token.expires_at)},
        )
        return token


def _check_id(name: str, value: int) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} must be a positive integer")


def _parse_token(response: httpx.Response) -> InstallationToken | None:
    """`{"token": "...", "expires_at": "2026-12-14T12:00:00Z", ...}` → token, or None."""
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    token, expires = body.get("token"), body.get("expires_at")
    if not isinstance(token, str) or not token or not isinstance(expires, str):
        return None
    try:
        expires_at = datetime.fromisoformat(expires)
    except ValueError:
        return None
    if expires_at.tzinfo is None:  # GitHub sends UTC with "Z"; a naive time would be a guess
        return None
    return InstallationToken(token=token, expires_at=expires_at.timestamp())


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, UTC).isoformat(timespec="seconds")
