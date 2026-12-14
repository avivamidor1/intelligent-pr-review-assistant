"""The GitHub REST client for one review job (M3.3).

Design: docs/avivops/phase-1/07-m3-plan.md. A `GitHubClient` is bound to one installation and
one repository (its ID for the token, its `owner/name` for the URLs), like the installation
tokens it uses (M3.2): it can't call another repository by mistake.

Every call goes through `_request`, which adds the installation token and sends with the
shared retry policy (`github_http.send`, M3.3a). A 401 means the token was rejected (expired
early, revoked, App reinstalled): the token is dropped from the cache and the call is tried
once more with a new one. `_paginate` follows GitHub's `Link: rel="next"` URLs as given, as
GitHub's pagination docs ask, and stops at a cap.

Endpoints (M3.3b): the pull request, its files, the file tree and file text at the base
commit (for the D6 repository context), and the PR's comments (for M4's upsert).

Every value put into a URL is checked first, because the paths and SHAs come from PR data:
a file path must be relative with no `.`/`..`/empty segments (httpx normalises `..`, so
`contents/../../x` would otherwise reach another endpoint, with our token) and is
percent-encoded per segment; SHAs must be hex; numbers must be positive.
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from avivops.adapter import GITHUB_MAX_LISTED_FILES
from avivops.github_auth import InstallationTokenProvider
from avivops.github_http import (
    GITHUB_API_URL,
    Clock,
    GitHubAPIError,
    GitHubNotFound,
    GitHubUnauthorized,
    GitHubUnavailable,
    Random,
    Sleep,
    github_headers,
    send,
)
from avivops.logging import get_logger

PER_PAGE = 100  # GitHub's maximum for most list endpoints
MAX_COMMENTS = 1_000  # comments are listed by ascending ID; ours is among the first
MAX_FILE_BYTES = 64 * 1024  # far more than the context keeps (12,000 characters at most)
MAX_COMMENT_CHARS = 65_536  # GitHub's limit for a comment body
RAW_MEDIA_TYPE = "application/vnd.github.raw+json"

_REPO_NAME = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")  # SHA-1, or SHA-256 repositories
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

log = get_logger("github_client")


@dataclass(frozen=True)
class TreeListing:
    paths: list[str]  # files as full paths; folders and submodules end with "/"
    truncated: bool  # GitHub cut the recursive tree (over 100,000 entries or 7 MB)


@dataclass(frozen=True)
class FileText:
    text: str
    truncated: bool  # the file was longer than the byte cap


@dataclass(frozen=True)
class IssueComment:
    id: int
    body: str
    user_login: str | None
    user_type: str | None
    app_client_id: str | None  # set when a GitHub App wrote it (performed_via_github_app)
    app_slug: str | None


class GitHubClient:
    def __init__(
        self,
        http: httpx.Client,
        tokens: InstallationTokenProvider,
        installation_id: int,
        repository_id: int,
        repo: str,
        *,
        sleep: Sleep = time.sleep,
        clock: Clock = time.time,
        rng: Random = random.random,
    ) -> None:
        self._http = http
        self._tokens = tokens
        self.installation_id = installation_id
        self.repository_id = repository_id
        if not _REPO_NAME.fullmatch(repo) or any(part in (".", "..") for part in repo.split("/")):
            raise ValueError("repo must be 'owner/name'")
        self.repo = repo
        self._base = f"/repos/{repo}"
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
        stream: bool = False,
        accept: str | None = None,
    ) -> httpx.Response:
        """One authenticated call. `path_or_url` is an API path (`/repos/...`) or a full URL
        from a `Link` header; either way it must be on api.github.com (checked by `send`)."""
        url = path_or_url if path_or_url.startswith(("http://", "https://")) else GITHUB_API_URL + path_or_url
        for renewed in (False, True):
            token = self._tokens.get(self.installation_id, self.repository_id)
            headers = github_headers()
            headers["Authorization"] = f"Bearer {token.token}"
            if accept:
                headers["Accept"] = accept
            try:
                return send(
                    self._http,
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=json,
                    idempotent=idempotent,
                    stream=stream,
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

    # -----------------------------------------------------------------------
    # Endpoints (M3.3b)
    # -----------------------------------------------------------------------

    def get_pull(self, number: int) -> dict[str, Any]:
        """The pull request, as GitHub returns it (the M1.4 adapter validates the shape)."""
        body = self._request("GET", f"{self._base}/pulls/{_positive(number)}").json()
        if not isinstance(body, dict):
            raise GitHubAPIError("GET pull: expected an object", method="GET")
        return body

    def list_pull_files(self, number: int) -> tuple[list[dict[str, Any]], bool]:
        """The PR's files, every page, up to GitHub's own cap of 3,000. (files, truncated)."""
        files, truncated = self._paginate(
            f"{self._base}/pulls/{_positive(number)}/files", max_items=GITHUB_MAX_LISTED_FILES
        )
        return files, truncated

    def get_tree_paths(self, commit_sha: str) -> TreeListing:
        """The repository's file list at a commit (recursive tree)."""
        commit = self._request("GET", f"{self._base}/git/commits/{_sha(commit_sha)}").json()
        tree_sha = commit.get("tree", {}).get("sha") if isinstance(commit, dict) else None
        if not isinstance(tree_sha, str) or not _SHA.fullmatch(tree_sha):
            raise GitHubAPIError("GET commit: no tree SHA in the response", method="GET")

        body = self._request(
            "GET", f"{self._base}/git/trees/{tree_sha}", params={"recursive": "1"}
        ).json()
        entries = body.get("tree") if isinstance(body, dict) else None
        if not isinstance(entries, list):
            raise GitHubAPIError("GET tree: expected a tree list", method="GET")
        paths: list[str] = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                continue
            kind = entry.get("type")
            if kind == "blob":
                paths.append(entry["path"])
            elif kind in ("tree", "commit"):  # a folder, or a submodule
                paths.append(entry["path"] + "/")
        return TreeListing(paths=paths, truncated=body.get("truncated") is True)

    def get_file_text(
        self, path: str, ref: str, *, max_bytes: int = MAX_FILE_BYTES
    ) -> FileText | None:
        """A file's text at a commit, cut to `max_bytes`. None if it doesn't exist there or is
        binary. Streamed, so a large file is never downloaded whole."""
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        url = f"{self._base}/contents/{_quoted_path(path)}"
        try:
            response = self._request(
                "GET", url, params={"ref": _sha(ref)}, stream=True, accept=RAW_MEDIA_TYPE
            )
        except GitHubNotFound:
            return None
        try:
            data, truncated = _read_capped(response, max_bytes)
        except httpx.TransportError as exc:
            raise GitHubUnavailable(
                f"GET contents: {type(exc).__name__} while reading", method="GET"
            ) from exc
        finally:
            response.close()
        if b"\x00" in data:  # binary: not context text
            return None
        text = data.decode("utf-8", errors="replace")
        if truncated:
            text = text.rstrip("\ufffd")  # a character cut in half at the cap
        return FileText(text=text, truncated=truncated)

    def list_issue_comments(self, number: int) -> list[IssueComment]:
        """The PR's conversation comments, oldest first, up to `MAX_COMMENTS`."""
        items, _ = self._paginate(
            f"{self._base}/issues/{_positive(number)}/comments", max_items=MAX_COMMENTS
        )
        return [_comment(item) for item in items]

    def create_issue_comment(self, number: int, body: str) -> IssueComment:
        """Post a comment. Not retried where GitHub may have created it already."""
        response = self._request(
            "POST",
            f"{self._base}/issues/{_positive(number)}/comments",
            json={"body": _comment_body(body)},
            idempotent=False,
        )
        return _comment(response.json())

    def update_issue_comment(self, comment_id: int, body: str) -> IssueComment:
        response = self._request(
            "PATCH",
            f"{self._base}/issues/comments/{_positive(comment_id)}",
            json={"body": _comment_body(body)},
        )
        return _comment(response.json())


# ---------------------------------------------------------------------------
# Checks and parsing
# ---------------------------------------------------------------------------


def _positive(value: int) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError("expected a positive integer")
    return value


def _sha(value: str) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise ValueError("expected a 40- or 64-character lowercase hex SHA")
    return value


def _quoted_path(path: str) -> str:
    """A repository file path, safe to put in a URL, or ValueError."""
    if not isinstance(path, str) or not path or path.startswith("/") or _CONTROL.search(path):
        raise ValueError("expected a relative file path")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("file path segments can't be empty, '.' or '..'")
    return "/".join(quote(part, safe="") for part in parts)


def _comment_body(body: str) -> str:
    if not isinstance(body, str) or not body:
        raise ValueError("a comment body must be a non-empty string")
    if len(body) > MAX_COMMENT_CHARS:
        raise ValueError(f"a comment body can't exceed {MAX_COMMENT_CHARS} characters")
    return body


def _read_capped(response: httpx.Response, max_bytes: int) -> tuple[bytes, bool]:
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        room = max_bytes - total
        if len(chunk) > room:
            chunks.append(chunk[:room])
            return b"".join(chunks), True
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks), False


def _comment(item: Any) -> IssueComment:
    """The fields of a comment M4 needs. An unexpected shape is an API error."""
    if not isinstance(item, dict) or type(item.get("id")) is not int or not isinstance(item.get("body"), str):
        raise GitHubAPIError("comment: unexpected response shape")
    user = item.get("user") if isinstance(item.get("user"), dict) else {}
    app = item.get("performed_via_github_app")
    app = app if isinstance(app, dict) else {}
    return IssueComment(
        id=item["id"],
        body=item["body"],
        user_login=_str(user.get("login")),
        user_type=_str(user.get("type")),
        app_client_id=_str(app.get("client_id")),
        app_slug=_str(app.get("slug")),
    )


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) else None
