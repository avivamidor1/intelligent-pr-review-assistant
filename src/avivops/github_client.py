"""The GitHub REST client for one review job (M3.3).

Design: docs/avivops/phase-1/07-m3-plan.md. A `GitHubClient` is bound to one installation and
one repository, like the installation tokens it uses (M3.2): it can't call another
repository by mistake.

Every call goes through `_request`, which adds the installation token and sends with the
shared retry policy (`github_http.send`, M3.3a). A 401 means the token was rejected (expired
early, revoked, App reinstalled): the token is dropped from the cache and the call is tried
once more with a new one. `_paginate` follows GitHub's `Link: rel="next"` URLs as given, as
GitHub's pagination docs ask, and stops at a cap.

The endpoints the review job needs are added in M3.3b.
"""

from __future__ import annotations

import random
import time
from typing import Any

import httpx

from avivops.github_auth import InstallationTokenProvider
from avivops.github_http import (
    GITHUB_API_URL,
    Clock,
    GitHubAPIError,
    GitHubUnauthorized,
    Random,
    Sleep,
    github_headers,
    send,
)
from avivops.logging import get_logger

PER_PAGE = 100  # GitHub's maximum for most list endpoints

log = get_logger("github_client")


class GitHubClient:
    def __init__(
        self,
        http: httpx.Client,
        tokens: InstallationTokenProvider,
        installation_id: int,
        repository_id: int,
        *,
        sleep: Sleep = time.sleep,
        clock: Clock = time.time,
        rng: Random = random.random,
    ) -> None:
        self._http = http
        self._tokens = tokens
        self.installation_id = installation_id
        self.repository_id = repository_id
        self._sleep = sleep
        self._clock = clock
        self._rng = rng

    # -----------------------------------------------------------------------
    # The request layer
    # -----------------------------------------------------------------------

    def _request(
        self,
        method: str,
        path_or_url: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        idempotent: bool = True,
    ) -> httpx.Response:
        """One authenticated call. `path_or_url` is an API path (`/repos/...`) or a full URL
        from a `Link` header; either way it must be on api.github.com (checked by `send`)."""
        url = path_or_url if path_or_url.startswith(("http://", "https://")) else GITHUB_API_URL + path_or_url
        for renewed in (False, True):
            token = self._tokens.get(self.installation_id, self.repository_id)
            headers = github_headers()
            headers["Authorization"] = f"Bearer {token.token}"
            try:
                return send(
                    self._http,
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=json,
                    idempotent=idempotent,
                    sleep=self._sleep,
                    clock=self._clock,
                    rng=self._rng,
                )
            except GitHubUnauthorized as exc:
                if renewed:
                    raise
                log.warning(
                    "github token rejected, renewing",
                    extra={
                        "installation_id": self.installation_id,
                        "repo_id": self.repository_id,
                        "method": method,
                        "path": exc.path,
                        "github_request_id": exc.request_id,
                    },
                )
                self._tokens.invalidate(self.installation_id, self.repository_id)
        raise AssertionError("unreachable: the loop returns or raises")  # pragma: no cover

    def _paginate(
        self, path: str, *, max_items: int, params: dict[str, Any] | None = None
    ) -> tuple[list[Any], bool]:
        """Every item of a list endpoint, up to `max_items`. Returns (items, truncated), where
        `truncated` means GitHub had more than were returned."""
        if max_items <= 0:
            raise ValueError("max_items must be positive")
        items: list[Any] = []
        url: str | None = path
        page_params: dict[str, Any] | None = {**(params or {}), "per_page": PER_PAGE}
        while url is not None:
            response = self._request("GET", url, params=page_params)
            page = response.json()
            if not isinstance(page, list):
                raise GitHubAPIError(
                    f"GET {response.url.path}: expected a list", method="GET", path=response.url.path
                )
            items.extend(page)
            next_url = response.links.get("next", {}).get("url")
            if len(items) >= max_items:
                return items[:max_items], len(items) > max_items or next_url is not None
            if not page:  # an empty page ends the list, whatever the header says
                break
            url = next_url
            page_params = None  # the `next` URL already carries the query
        return items, False
