"""AvivOps M3.3a/b: GitHubClient (token, 401 renewal, pagination) and endpoints. Offline."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from agent_workflow.schemas import PRInput
from avivops.adapter import adapt_pull_request
from avivops.github_auth import InstallationTokenProvider
from avivops.github_client import (
    MAX_COMMENT_CHARS,
    PER_PAGE,
    RAW_MEDIA_TYPE,
    FileText,
    GitHubClient,
    IssueComment,
)
from avivops.github_http import (
    GitHubAPIError,
    GitHubNotFound,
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
        http, tokens, INSTALLATION, REPO_ID, "octo/sandbox",
        sleep=lambda s: None, clock=lambda: NOW, rng=lambda: 0.0,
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


# ---------------------------------------------------------------------------
# Endpoints (M3.3b)
# ---------------------------------------------------------------------------

FIXTURES = Path(__file__).parent / "fixtures" / "github"
BASE = f"{API}/repos/octo/sandbox"
COMMIT = "a" * 40
TREE = "b" * 40


def _fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def routes(table: dict[str, Handler | httpx.Response]) -> Handler:
    """Dispatch on the request path; unknown paths are 404."""

    def handler(request: httpx.Request) -> httpx.Response:
        answer = table.get(request.url.path)
        if answer is None:
            return httpx.Response(404, json={"message": "Not Found"})
        return answer(request) if callable(answer) else answer

    return handler


@pytest.mark.parametrize("name", ["pallets_flask_6168", "fastapi_fastapi_16683", "pallets_click_3910"])
def test_pull_and_files_from_recorded_prs_adapt_to_valid_input(app_settings, name: str) -> None:
    pull, files = _fixture(f"{name}_pull.json"), _fixture(f"{name}_files.json")
    number = pull["number"]
    per_page = 5  # GitHub chooses the page size; small pages exercise pagination

    def files_page(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        chunk = files[(page - 1) * per_page : page * per_page]
        headers = {}
        if page * per_page < len(files):
            headers["link"] = f'<{BASE}/pulls/{number}/files?per_page=100&page={page + 1}>; rel="next"'
        return httpx.Response(200, json=chunk, headers=headers)

    client, _ = make_client(
        app_settings,
        routes({f"/repos/octo/sandbox/pulls/{number}": httpx.Response(200, json=pull),
                f"/repos/octo/sandbox/pulls/{number}/files": files_page}),
    )
    got_pull = client.get_pull(number)
    got_files, truncated = client.list_pull_files(number)
    assert got_pull == pull and got_files == files and truncated is False
    adapted = adapt_pull_request(got_pull, got_files)
    PRInput.model_validate(adapted.raw_pr)


def test_list_pull_files_stops_at_3000(app_settings) -> None:
    def page(request: httpx.Request) -> httpx.Response:
        n = int(request.url.params.get("page", "1"))
        items = [{"filename": f"f{n}_{i}.py"} for i in range(100)]
        link = f'<{BASE}/pulls/7/files?per_page=100&page={n + 1}>; rel="next"'
        return httpx.Response(200, json=items, headers={"link": link})

    client, fake = make_client(app_settings, routes({"/repos/octo/sandbox/pulls/7/files": page}))
    files, truncated = client.list_pull_files(7)
    assert len(files) == 3000 and truncated is True
    assert len(fake.api_requests) == 30


def test_get_pull_404_raises(app_settings) -> None:
    client, _ = make_client(app_settings, routes({}))
    with pytest.raises(GitHubNotFound):
        client.get_pull(1)


def test_get_tree_paths_resolves_commit_then_tree(app_settings) -> None:
    tree = {
        "sha": TREE,
        "truncated": False,
        "tree": [
            {"path": "README.md", "type": "blob", "mode": "100644"},
            {"path": "src", "type": "tree", "mode": "040000"},
            {"path": "src/app.py", "type": "blob", "mode": "100644"},
            {"path": "vendor/lib", "type": "commit", "mode": "160000"},
            {"path": "link", "type": "blob", "mode": "120000"},
            {"type": "blob"},  # no path: skipped
            "junk",
        ],
    }
    client, fake = make_client(
        app_settings,
        routes({f"/repos/octo/sandbox/git/commits/{COMMIT}": httpx.Response(200, json={"tree": {"sha": TREE}}),
                f"/repos/octo/sandbox/git/trees/{TREE}": httpx.Response(200, json=tree)}),
    )
    listing = client.get_tree_paths(COMMIT)
    assert listing.paths == ["README.md", "src/", "src/app.py", "vendor/lib/", "link"]
    assert listing.truncated is False
    assert [r.url.path for r in fake.api_requests] == [
        f"/repos/octo/sandbox/git/commits/{COMMIT}",
        f"/repos/octo/sandbox/git/trees/{TREE}",
    ]
    assert fake.api_requests[1].url.params["recursive"] == "1"


def test_get_tree_paths_passes_truncated_flag(app_settings) -> None:
    client, _ = make_client(
        app_settings,
        routes({f"/repos/octo/sandbox/git/commits/{COMMIT}": httpx.Response(200, json={"tree": {"sha": TREE}}),
                f"/repos/octo/sandbox/git/trees/{TREE}": httpx.Response(200, json={"tree": [], "truncated": True})}),
    )
    assert client.get_tree_paths(COMMIT).truncated is True


@pytest.mark.parametrize("commit", [{}, {"tree": {}}, {"tree": {"sha": "nothex"}}, []])
def test_get_tree_paths_rejects_bad_commit(app_settings, commit) -> None:
    client, _ = make_client(
        app_settings, routes({f"/repos/octo/sandbox/git/commits/{COMMIT}": httpx.Response(200, json=commit)})
    )
    with pytest.raises(GitHubAPIError, match="tree SHA"):
        client.get_tree_paths(COMMIT)


# --- file text ---------------------------------------------------------------


class Chunks(httpx.SyncByteStream):
    """A response body served in chunks, recording how many were read."""

    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.served = 0

    def __iter__(self):
        for chunk in self.chunks:
            self.served += 1
            yield chunk


def file_route(stream: httpx.SyncByteStream | bytes, path: str = "README.md") -> dict:
    def answer(request: httpx.Request) -> httpx.Response:
        if isinstance(stream, bytes):
            return httpx.Response(200, content=stream)
        return httpx.Response(200, stream=stream)

    return {f"/repos/octo/sandbox/contents/{path}": answer}


def test_get_file_text_reads_raw_at_ref(app_settings) -> None:
    client, fake = make_client(app_settings, routes(file_route(b"# Hello\n")))
    assert client.get_file_text("README.md", COMMIT) == FileText(text="# Hello\n", truncated=False)
    (request,) = fake.api_requests
    assert request.headers["Accept"] == RAW_MEDIA_TYPE
    assert request.url.params["ref"] == COMMIT


def test_get_file_text_404_is_none(app_settings) -> None:
    client, _ = make_client(app_settings, routes({}))
    assert client.get_file_text("AGENTS.md", COMMIT) is None


def test_get_file_text_stops_reading_at_cap(app_settings) -> None:
    stream = Chunks([b"a" * 1000] * 50)
    client, _ = make_client(app_settings, routes(file_route(stream)))
    result = client.get_file_text("README.md", COMMIT, max_bytes=2500)
    assert result == FileText(text="a" * 2500, truncated=True)
    assert stream.served == 3  # never read the other 47 chunks


def test_get_file_text_exactly_at_cap_is_not_truncated(app_settings) -> None:
    client, _ = make_client(app_settings, routes(file_route(b"x" * 100)))
    assert client.get_file_text("README.md", COMMIT, max_bytes=100) == FileText("x" * 100, False)


def test_get_file_text_cut_mid_character_drops_the_half(app_settings) -> None:
    data = "é".encode() * 10  # 2 bytes each
    client, _ = make_client(app_settings, routes(file_route(data)))
    assert client.get_file_text("README.md", COMMIT, max_bytes=5) == FileText("éé", True)


def test_get_file_text_invalid_utf8_is_replaced(app_settings) -> None:
    client, _ = make_client(app_settings, routes(file_route(b"ok \xff end")))
    assert client.get_file_text("README.md", COMMIT).text == "ok � end"


def test_get_file_text_binary_is_none(app_settings) -> None:
    client, _ = make_client(app_settings, routes(file_route(b"\x89PNG\r\n\x1a\n\x00\x00")))
    assert client.get_file_text("README.md", COMMIT) is None


def test_get_file_text_encodes_path_segments(app_settings) -> None:
    client, fake = make_client(app_settings, lambda r: httpx.Response(200, content=b"x"))
    client.get_file_text("docs/My Notes #1?.md", COMMIT)
    assert fake.api_requests[0].url.raw_path.decode().startswith(
        "/repos/octo/sandbox/contents/docs/My%20Notes%20%231%3F.md?"
    )


@pytest.mark.parametrize(
    "path",
    ["", "/etc/passwd", "../x", "a/../../b", "a/./b", "a//b", "a/", ".", "..", "a\nb", "a\x00b"],
)
def test_get_file_text_rejects_unsafe_paths(app_settings, path: str) -> None:
    client, fake = make_client(app_settings, lambda r: httpx.Response(200, content=b"x"))
    with pytest.raises(ValueError):
        client.get_file_text(path, COMMIT)
    assert fake.api_requests == []


@pytest.mark.parametrize("ref", ["main", "A" * 40, "a" * 39, "a" * 41, "", "a" * 40 + "\n"])
def test_bad_shas_rejected(app_settings, ref: str) -> None:
    client, fake = make_client(app_settings, lambda r: httpx.Response(200, content=b"x"))
    with pytest.raises(ValueError):
        client.get_file_text("README.md", ref)
    with pytest.raises(ValueError):
        client.get_tree_paths(ref)
    assert fake.api_requests == []


def test_sha256_ref_accepted(app_settings) -> None:
    client, _ = make_client(app_settings, routes(file_route(b"x")))
    assert client.get_file_text("README.md", "c" * 64) is not None


@pytest.mark.parametrize("value", [0, -3, True, "5"])
def test_numbers_must_be_positive_ints(app_settings, value) -> None:
    client, fake = make_client(app_settings, lambda r: httpx.Response(200, json={}))
    for call in (client.get_pull, client.list_pull_files, client.list_issue_comments):
        with pytest.raises(ValueError):
            call(value)
    with pytest.raises(ValueError):
        client.update_issue_comment(value, "x")
    assert fake.api_requests == []


@pytest.mark.parametrize("repo", ["octo", "octo/sandbox/x", "../x", "octo/..", "octo/sand box", ""])
def test_repo_name_checked(app_settings, repo: str) -> None:
    with pytest.raises(ValueError):
        GitHubClient(new_http_client(), None, INSTALLATION, REPO_ID, repo)  # type: ignore[arg-type]


# --- comments ----------------------------------------------------------------

APP_COMMENT = {
    "id": 11,
    "body": "<!-- avivops:review v1 sha=abc -->\nreview",
    "user": {"login": "avivops[bot]", "type": "Bot"},
    "performed_via_github_app": {"id": 1, "slug": "avivops", "client_id": "Iv23liTestClient0001"},
}
HUMAN_COMMENT = {"id": 12, "body": "LGTM", "user": {"login": "octocat", "type": "User"},
                 "performed_via_github_app": None}


def test_list_issue_comments_parses_author_fields(app_settings) -> None:
    client, _ = make_client(
        app_settings,
        routes({"/repos/octo/sandbox/issues/3/comments": httpx.Response(200, json=[APP_COMMENT, HUMAN_COMMENT])}),
    )
    assert client.list_issue_comments(3) == [
        IssueComment(11, APP_COMMENT["body"], "avivops[bot]", "Bot", "Iv23liTestClient0001", "avivops"),
        IssueComment(12, "LGTM", "octocat", "User", None, None),
    ]


def test_comment_with_deleted_user_parses(app_settings) -> None:
    ghost = {"id": 13, "body": "x", "user": None}
    client, _ = make_client(
        app_settings, routes({"/repos/octo/sandbox/issues/3/comments": httpx.Response(200, json=[ghost])})
    )
    assert client.list_issue_comments(3) == [IssueComment(13, "x", None, None, None, None)]


@pytest.mark.parametrize("item", [{"body": "x"}, {"id": "1", "body": "x"}, {"id": 1}, "x"])
def test_malformed_comment_is_api_error(app_settings, item) -> None:
    client, _ = make_client(
        app_settings, routes({"/repos/octo/sandbox/issues/3/comments": httpx.Response(200, json=[item])})
    )
    with pytest.raises(GitHubAPIError):
        client.list_issue_comments(3)


def test_create_issue_comment_is_a_non_idempotent_post(app_settings) -> None:
    client, fake = make_client(
        app_settings, routes({"/repos/octo/sandbox/issues/3/comments": httpx.Response(201, json=APP_COMMENT)})
    )
    assert client.create_issue_comment(3, "hello").id == 11
    (request,) = fake.api_requests
    assert request.method == "POST" and json.loads(request.content) == {"body": "hello"}

    client, fake = make_client(app_settings, lambda r: httpx.Response(500))
    with pytest.raises(GitHubUnavailable):
        client.create_issue_comment(3, "hello")
    assert len(fake.api_requests) == 1  # a 5xx may mean it was created: no retry


def test_update_issue_comment_patches(app_settings) -> None:
    client, fake = make_client(
        app_settings, routes({"/repos/octo/sandbox/issues/comments/11": httpx.Response(200, json=APP_COMMENT)})
    )
    assert client.update_issue_comment(11, "new").id == 11
    (request,) = fake.api_requests
    assert request.method == "PATCH" and json.loads(request.content) == {"body": "new"}


@pytest.mark.parametrize("body", ["", "x" * (MAX_COMMENT_CHARS + 1), None])
def test_comment_body_checked_before_sending(app_settings, body) -> None:
    client, fake = make_client(app_settings, lambda r: httpx.Response(201, json=APP_COMMENT))
    with pytest.raises(ValueError):
        client.create_issue_comment(3, body)
    with pytest.raises(ValueError):
        client.update_issue_comment(11, body)
    assert fake.api_requests == []


def test_comment_body_at_limit_is_sent(app_settings) -> None:
    client, fake = make_client(app_settings, lambda r: httpx.Response(201, json=APP_COMMENT))
    client.create_issue_comment(3, "x" * MAX_COMMENT_CHARS)
    assert len(fake.api_requests) == 1
