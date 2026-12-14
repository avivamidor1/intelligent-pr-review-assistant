"""AvivOps M3.3a: GitHubClient request layer (token, 401 renewal, pagination). Offline."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest

from avivops.github_auth import InstallationTokenProvider
from avivops.github_client import PER_PAGE, GitHubClient
from avivops.github_http import (
    GitHubAPIError,
    GitHubUnauthorized,
    GitHubUnavailable,
    new_http_client,
)

NOW = 1_800_000_000.0
INSTALLATION = 192455962
REPO_ID = 555001
API = "https://api.github.com"
LIST_PATH = "/repos/octo/sandbox/issues/1/comments"

Handler = Callable[[httpx.Request], httpx.Response]


class FakeGitHub:
    """The token endpoint (a new token per request) plus an API handler set by each test."""

    def __init__(self, api: Handler) -> None:
        self.api = api
        self.tokens_issued = 0
        self.api_requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_tokens"):
            self.tokens_issued += 1
            expires = datetime.fromtimestamp(NOW + 3600, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            return httpx.Response(201, json={"token": f"tok-{self.tokens_issued}", "expires_at": expires})
        self.api_requests.append(request)
        return self.api(request)


def make_client(app_settings, api: Handler) -> tuple[GitHubClient, FakeGitHub]:
    fake = FakeGitHub(api)
    http = new_http_client(httpx.MockTransport(fake))
    tokens = InstallationTokenProvider(app_settings, http, clock=lambda: NOW, sleep=lambda s: None)
    client = GitHubClient(
        http, tokens, INSTALLATION, REPO_ID, sleep=lambda s: None, clock=lambda: NOW, rng=lambda: 0.0
    )
    return client, fake


# ---------------------------------------------------------------------------
# Token handling
# ---------------------------------------------------------------------------


def test_request_sends_installation_token(app_settings) -> None:
    client, fake = make_client(app_settings, lambda r: httpx.Response(200, json={"ok": 1}))
    assert client._request("GET", "/repos/octo/sandbox").json() == {"ok": 1}
    client._request("GET", "/repos/octo/sandbox")
    assert [r.headers["Authorization"] for r in fake.api_requests] == ["Bearer tok-1"] * 2
    assert fake.tokens_issued == 1  # cached across calls
    assert str(fake.api_requests[0].url) == f"{API}/repos/octo/sandbox"


def test_401_renews_token_once_and_retries(app_settings) -> None:
    answers = [httpx.Response(401, json={"message": "Bad credentials"}), httpx.Response(200, json={})]
    client, fake = make_client(app_settings, lambda r: answers.pop(0))
    assert client._request("GET", "/repos/octo/sandbox").status_code == 200
    assert [r.headers["Authorization"] for r in fake.api_requests] == ["Bearer tok-1", "Bearer tok-2"]
    assert fake.tokens_issued == 2


def test_second_401_raises(app_settings) -> None:
    client, fake = make_client(app_settings, lambda r: httpx.Response(401, json={"message": "no"}))
    with pytest.raises(GitHubUnauthorized) as info:
        client._request("GET", "/repos/octo/sandbox")
    assert len(fake.api_requests) == 2 and fake.tokens_issued == 2
    assert "tok-" not in str(info.value)


def test_non_idempotent_flag_reaches_transport(app_settings) -> None:
    client, fake = make_client(app_settings, lambda r: httpx.Response(502))
    with pytest.raises(GitHubUnavailable, match="502"):
        client._request("POST", LIST_PATH, json={"body": "x"}, idempotent=False)
    assert len(fake.api_requests) == 1  # no retry after a 5xx for a create


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------


def paged(total: int, *, next_host: str = API) -> Handler:
    """A list endpoint with `total` items, served PER_PAGE at a time with Link headers."""

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        start = (page - 1) * PER_PAGE
        items = [{"id": i} for i in range(start, min(start + PER_PAGE, total))]
        headers = {}
        if start + PER_PAGE < total:
            headers["link"] = (
                f'<{next_host}{LIST_PATH}?per_page={PER_PAGE}&page={page + 1}>; rel="next", '
                f'<{next_host}{LIST_PATH}?per_page={PER_PAGE}&page=99>; rel="last"'
            )
        return httpx.Response(200, json=items, headers=headers)

    return handler


def test_paginate_follows_next_links(app_settings) -> None:
    client, fake = make_client(app_settings, paged(250))
    items, truncated = client._paginate(LIST_PATH, max_items=3000)
    assert [item["id"] for item in items] == list(range(250))
    assert truncated is False
    assert [r.url.params.get("page") for r in fake.api_requests] == [None, "2", "3"]
    assert fake.api_requests[0].url.params["per_page"] == str(PER_PAGE)
    # Later pages use the Link URL as given: no duplicated query parameters.
    assert fake.api_requests[1].url.params.get_list("per_page") == [str(PER_PAGE)]


def test_paginate_passes_extra_params(app_settings) -> None:
    client, fake = make_client(app_settings, paged(3))
    client._paginate(LIST_PATH, max_items=10, params={"sort": "created"})
    assert fake.api_requests[0].url.params["sort"] == "created"


def test_paginate_stops_at_cap(app_settings) -> None:
    client, fake = make_client(app_settings, paged(1000))
    items, truncated = client._paginate(LIST_PATH, max_items=150)
    assert len(items) == 150 and truncated is True
    assert len(fake.api_requests) == 2  # never fetched past the cap


def test_paginate_exact_cap_without_more_is_not_truncated(app_settings) -> None:
    client, _ = make_client(app_settings, paged(200))
    items, truncated = client._paginate(LIST_PATH, max_items=200)
    assert len(items) == 200 and truncated is False


def test_paginate_exact_cap_with_more_is_truncated(app_settings) -> None:
    client, _ = make_client(app_settings, paged(201))
    items, truncated = client._paginate(LIST_PATH, max_items=200)
    assert len(items) == 200 and truncated is True


def test_paginate_refuses_foreign_link_host(app_settings) -> None:
    client, fake = make_client(app_settings, paged(250, next_host="https://evil.example.com"))
    with pytest.raises(GitHubAPIError, match="refused"):
        client._paginate(LIST_PATH, max_items=3000)
    assert len(fake.api_requests) == 1  # the token never went to the other host


def test_paginate_empty_page_ends_the_list(app_settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[], headers={"link": f'<{API}{LIST_PATH}?page=2>; rel="next"'})

    client, fake = make_client(app_settings, handler)
    assert client._paginate(LIST_PATH, max_items=10) == ([], False)
    assert len(fake.api_requests) == 1


def test_paginate_rejects_non_list(app_settings) -> None:
    client, _ = make_client(app_settings, lambda r: httpx.Response(200, json={"message": "?"}))
    with pytest.raises(GitHubAPIError, match="expected a list"):
        client._paginate(LIST_PATH, max_items=10)


def test_paginate_rejects_bad_cap(app_settings) -> None:
    client, _ = make_client(app_settings, paged(1))
    with pytest.raises(ValueError):
        client._paginate(LIST_PATH, max_items=0)
