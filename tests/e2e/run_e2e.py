"""AvivOps end-to-end test (M9.1): the deployed service reviews a real pull request.

Design: docs/avivops/phase-1/13-m9-plan.md, decisions 1–2. **Makes paid calls** (two
simple-path reviews, about $0.02 of Anthropic usage), so it's a script, not a pytest test:
`pytest` never collects it (its name doesn't start with `test_`). Its logic is tested offline in
`test_run_e2e.py`. It runs from `e2e.yml` (M9.4) or by hand, against a live workload:

    E2E_GITHUB_TOKEN_FILE=~/.avivops/e2e_token uv run python tests/e2e/run_e2e.py

One run:
1. Preflight (free): `GET /healthz` → 200 `{"status":"ok"}`, an unsigned webhook → 401, the token
   can read the test repository. Nothing is created if any of these fails.
2. Sweep: branches `avivops-e2e/*` whose last commit is older than an hour (left by a run that
   died before its cleanup): close their open PRs, delete the branches. Nothing else is touched.
3. A branch `avivops-e2e/<UTC time>-<run id>` from the default branch, one commit adding a small
   docs file (the engine's cheapest path), and a non-draft PR (drafts aren't reviewed).
4. Wait for exactly one comment by our App (`performed_via_github_app.client_id`, the check the
   service itself uses) whose marker names the head SHA. A failure notice, a degraded or a
   fallback review fails the run: the point is to prove the full loop, Anthropic included.
5. A second commit; wait until the **same** comment names the new SHA.
6. Always: close the PR and delete the branch, each attempted on its own. A failed cleanup fails
   the run. The closed PR stays in the test repository as a record.

Configuration (environment): `E2E_GITHUB_TOKEN` or `E2E_GITHUB_TOKEN_FILE` (exactly one; a
fine-grained token for the test repository only), `E2E_REPO`, `E2E_APP_CLIENT_ID`, `AVIVOPS_URL`,
optional `E2E_REVIEW_TIMEOUT_S`, `E2E_POLL_S`, `E2E_RUN_ID` (else `GITHUB_RUN_ID`, else random).

`--check-token` only checks that the token can read the test repository (one free GitHub call,
no service call, nothing created). e2e.yml runs it before resuming the workload, so a missing or
expired token (it expires 2027-03-15) fails before the load balancer costs anything.

Output: progress lines on stdout and, in Actions, a summary in `GITHUB_STEP_SUMMARY`. Never the
token; of a comment, only its marker. Exit 0 passed, 1 failed, 2 bad configuration or usage.
"""

from __future__ import annotations

import base64
import os
import re
import secrets
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from avivops.github_http import (
    GITHUB_API_URL,
    GitHubAPIError,
    GitHubError,
    GitHubNotFound,
    github_headers,
    new_http_client,
    send,
)
from avivops.render import parse_marker

BRANCH_PREFIX = "avivops-e2e/"
SWEEP_AGE = timedelta(hours=1)
DEFAULT_REVIEW_TIMEOUT_S = 300.0
DEFAULT_POLL_S = 5.0
MAX_TOKEN_FILE_BYTES = 1024
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_RUN_ID = re.compile(r"[A-Za-z0-9-]{1,40}")
# The renderer's warning lines (failure notice, degraded, fallback). Model text can't start a
# line with `>` (render.py escapes leading block characters), so only the renderer writes these.
_WARNING_LINE = re.compile(r"^> ⚠️ ", re.MULTILINE)

Clock = Callable[[], float]
Sleep = Callable[[float], None]
Say = Callable[[str], None]


class E2EFailure(Exception):
    """The run failed. The message is safe to print (no token, no PR content). `result` holds
    what the run got to (the PR link, timings), when it got as far as creating anything."""

    def __init__(self, message: str, result: Result | None = None) -> None:
        super().__init__(message)
        self.result = result


class ConfigError(Exception):
    """The configuration is missing or invalid."""


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    repo: str
    app_client_id: str
    service_url: str
    run_id: str
    token: str = field(repr=False)
    review_timeout_s: float = DEFAULT_REVIEW_TIMEOUT_S
    poll_s: float = DEFAULT_POLL_S

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Config:
        repo = _required(env, "E2E_REPO")
        if not _REPO.fullmatch(repo):
            raise ConfigError("E2E_REPO must be owner/name")
        service_url = _required(env, "AVIVOPS_URL").rstrip("/")
        if not service_url.startswith("https://"):
            raise ConfigError("AVIVOPS_URL must be an https:// URL")
        run_id = env.get("E2E_RUN_ID") or env.get("GITHUB_RUN_ID") or secrets.token_hex(4)
        if not _RUN_ID.fullmatch(run_id):
            raise ConfigError("E2E_RUN_ID must be letters, digits or '-', at most 40")
        return cls(
            repo=repo,
            app_client_id=_required(env, "E2E_APP_CLIENT_ID"),
            service_url=service_url,
            run_id=run_id,
            token=_token(env),
            review_timeout_s=_positive(env, "E2E_REVIEW_TIMEOUT_S", DEFAULT_REVIEW_TIMEOUT_S),
            poll_s=_positive(env, "E2E_POLL_S", DEFAULT_POLL_S),
        )


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is not set")
    return value


def _positive(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a number") from None
    if value <= 0:
        raise ConfigError(f"{name} must be positive")
    return value


def _token(env: Mapping[str, str]) -> str:
    direct, path = env.get("E2E_GITHUB_TOKEN", ""), env.get("E2E_GITHUB_TOKEN_FILE", "")
    if direct and path:
        raise ConfigError("set E2E_GITHUB_TOKEN or E2E_GITHUB_TOKEN_FILE, not both")
    if path:
        file = Path(path).expanduser()
        try:
            if file.stat().st_size > MAX_TOKEN_FILE_BYTES:
                raise ConfigError("E2E_GITHUB_TOKEN_FILE is too large to be a token")
            direct = file.read_text(encoding="utf-8")
        except OSError as exc:
            raise ConfigError(f"E2E_GITHUB_TOKEN_FILE can't be read ({type(exc).__name__})") from None
    token = direct.strip()
    if not token:
        raise ConfigError("E2E_GITHUB_TOKEN or E2E_GITHUB_TOKEN_FILE is not set")
    if any(c.isspace() for c in token):
        raise ConfigError("the token contains whitespace")
    return token


# ---------------------------------------------------------------------------
# The test repository, through the service's own GitHub transport
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Comment:
    id: int
    url: str
    body: str
    app_client_id: str | None


class Sandbox:
    """The few GitHub calls the E2E needs, on one repository, with a fine-grained token."""

    def __init__(self, http: httpx.Client, token: str, repo: str, *, sleep: Sleep = time.sleep) -> None:
        self._http = http
        self._headers = github_headers() | {"Authorization": f"Bearer {token}"}
        self._base = f"{GITHUB_API_URL}/repos/{repo}"
        self._sleep = sleep
        self.owner = repo.split("/", 1)[0]

    def _call(self, method: str, path: str, *, idempotent: bool = True, **kwargs: Any) -> Any:
        response = send(
            self._http, method, self._base + path, headers=self._headers, idempotent=idempotent,
            sleep=self._sleep, **kwargs,
        )
        return response.json() if response.content else None

    def default_branch(self) -> str:
        return str(self._call("GET", "")["default_branch"])

    def branch_head(self, branch: str) -> str:
        return str(self._call("GET", f"/git/ref/heads/{branch}")["object"]["sha"])

    def branches_with_prefix(self, prefix: str) -> list[tuple[str, str]]:
        """(branch name, head SHA) of every branch whose name starts with `prefix`."""
        refs = self._call("GET", f"/git/matching-refs/heads/{prefix}", params={"per_page": 100}) or []
        return [(ref["ref"].removeprefix("refs/heads/"), ref["object"]["sha"]) for ref in refs]

    def commit_time(self, sha: str) -> datetime:
        date = self._call("GET", f"/git/commits/{sha}")["committer"]["date"]
        return datetime.fromisoformat(date.replace("Z", "+00:00"))

    def create_branch(self, branch: str, sha: str) -> None:
        self._call("POST", "/git/refs", idempotent=False, json={"ref": f"refs/heads/{branch}", "sha": sha})

    def put_file(self, branch: str, path: str, text: str, message: str, blob_sha: str | None = None) -> tuple[str, str]:
        """Create or replace one file with one commit. Returns (commit SHA, blob SHA)."""
        payload = {
            "message": message,
            "content": base64.b64encode(text.encode()).decode(),
            "branch": branch,
        }
        if blob_sha:
            payload["sha"] = blob_sha
        data = self._call("PUT", f"/contents/{path}", idempotent=False, json=payload)
        return str(data["commit"]["sha"]), str(data["content"]["sha"])

    def open_pull(self, branch: str, base: str, title: str, body: str) -> tuple[int, str]:
        data = self._call(
            "POST", "/pulls", idempotent=False,
            json={"title": title, "head": branch, "base": base, "body": body, "draft": False},
        )
        return int(data["number"]), str(data["html_url"])

    def open_pulls_for(self, branch: str) -> list[int]:
        pulls = self._call("GET", "/pulls", params={"state": "open", "head": f"{self.owner}:{branch}"}) or []
        return [int(pull["number"]) for pull in pulls]

    def close_pull(self, number: int) -> None:
        self._call("PATCH", f"/pulls/{number}", json={"state": "closed"})

    def delete_branch(self, branch: str) -> None:
        """Delete the branch; one that's already gone counts as deleted."""
        try:
            self._call("DELETE", f"/git/refs/heads/{branch}")
        except GitHubNotFound:
            pass
        except GitHubAPIError as exc:
            if exc.status != 422:  # 422 "Reference does not exist"
                raise

    def comments(self, number: int) -> list[Comment]:
        items = self._call("GET", f"/issues/{number}/comments", params={"per_page": 100}) or []
        result = []
        for item in items:
            app = item.get("performed_via_github_app")
            client_id = app.get("client_id") if isinstance(app, dict) else None
            result.append(Comment(int(item["id"]), str(item.get("html_url", "")), str(item.get("body") or ""), client_id))
        return result


# ---------------------------------------------------------------------------
# The steps
# ---------------------------------------------------------------------------


def preflight(service: httpx.Client, url: str, sandbox: Sandbox) -> None:
    """Free checks before anything is created."""
    try:
        health = service.get(f"{url}/healthz")
        unsigned = service.post(f"{url}/webhooks/github", content=b"{}", headers={"Content-Type": "application/json"})
    except httpx.HTTPError as exc:
        raise E2EFailure(f"preflight: the service didn't answer ({type(exc).__name__}); is the workload live?") from None
    if health.status_code != 200 or _json(health) != {"status": "ok"}:
        raise E2EFailure(f"preflight: GET /healthz answered {health.status_code}, expected 200 {{\"status\":\"ok\"}}")
    if unsigned.status_code != 401:
        raise E2EFailure(f"preflight: an unsigned webhook got {unsigned.status_code}, expected 401")
    try:
        sandbox.default_branch()
    except GitHubError as exc:
        raise E2EFailure(f"preflight: the token can't read the test repository ({exc})") from None


def sweep(sandbox: Sandbox, now: datetime, say: Say) -> list[str]:
    """Close the PRs of, and delete, `avivops-e2e/*` branches older than SWEEP_AGE."""
    removed = []
    for branch, sha in sandbox.branches_with_prefix(BRANCH_PREFIX):
        if not branch.startswith(BRANCH_PREFIX) or now - sandbox.commit_time(sha) < SWEEP_AGE:
            continue
        for number in sandbox.open_pulls_for(branch):
            sandbox.close_pull(number)
        sandbox.delete_branch(branch)
        say(f"swept a leftover branch: {branch}")
        removed.append(branch)
    return removed


@dataclass(frozen=True)
class Review:
    comment_id: int
    url: str
    seconds: float


def wait_for_review(
    sandbox: Sandbox,
    pull: int,
    head_sha: str,
    *,
    app_client_id: str,
    timeout_s: float,
    poll_s: float,
    clock: Clock = time.monotonic,
    sleep: Sleep = time.sleep,
    same_comment: int | None = None,
) -> Review:
    """Wait for our one comment to name `head_sha` as a clean review (no warning notice)."""
    started = clock()
    last_seen = "no AvivOps comment yet"
    while True:
        ours = [c for c in sandbox.comments(pull) if c.app_client_id == app_client_id and parse_marker(c.body)]
        if len(ours) > 1:
            raise E2EFailure(f"{len(ours)} AvivOps comments on the PR, expected one")
        if ours:
            comment = ours[0]
            marker = parse_marker(comment.body)
            assert marker is not None  # filtered above
            if same_comment is not None and comment.id != same_comment:
                raise E2EFailure(f"the AvivOps comment changed ({same_comment} → {comment.id}); expected an update in place")
            if marker.sha == head_sha:
                if marker.failed:
                    raise E2EFailure(f"the service posted a failure notice for {head_sha[:12]} ({comment.url})")
                if _WARNING_LINE.search(comment.body):
                    raise E2EFailure(f"the review for {head_sha[:12]} is degraded or a fallback ({comment.url})")
                return Review(comment.id, comment.url, round(clock() - started, 1))
            last_seen = f"the comment names {marker.sha[:12]}"
        if clock() - started >= timeout_s:
            raise E2EFailure(f"no review for {head_sha[:12]} after {timeout_s:.0f} s ({last_seen})")
        sleep(poll_s)


@dataclass
class Result:
    branch: str
    pull_url: str | None = None
    comment_url: str | None = None
    first_review_s: float | None = None
    update_s: float | None = None
    swept: list[str] = field(default_factory=list)
    cleanup_errors: list[str] = field(default_factory=list)


def run(
    config: Config,
    sandbox: Sandbox,
    service: httpx.Client,
    *,
    say: Say = print,
    clock: Clock = time.monotonic,
    sleep: Sleep = time.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Result:
    """One E2E run. Raises E2EFailure (after cleaning up) if anything fails."""
    preflight(service, config.service_url, sandbox)
    say("preflight: /healthz 200, unsigned webhook 401, test repository readable")
    stamp = now().strftime("%Y%m%d-%H%M%S")
    result = Result(branch=f"{BRANCH_PREFIX}{stamp}-{config.run_id}")
    result.swept = sweep(sandbox, now(), say)

    created = False
    pull: int | None = None
    failure: str | None = None
    wait = dict(app_client_id=config.app_client_id, timeout_s=config.review_timeout_s, poll_s=config.poll_s, clock=clock, sleep=sleep)
    try:
        base = sandbox.default_branch()
        sandbox.create_branch(result.branch, sandbox.branch_head(base))
        created = True
        path = f"e2e/{stamp}-{config.run_id}.md"
        head, blob = sandbox.put_file(result.branch, path, _note(config.run_id, 1), f"docs: AvivOps E2E note {config.run_id}")
        pull, result.pull_url = sandbox.open_pull(
            result.branch, base, f"AvivOps E2E {config.run_id}",
            "Opened by the AvivOps end-to-end test (M9). It is closed and its branch deleted automatically.",
        )
        say(f"opened {result.pull_url} at {head[:12]}")

        first = wait_for_review(sandbox, pull, head, **wait)
        result.comment_url, result.first_review_s = first.url, first.seconds
        say(f"review for {head[:12]} after {first.seconds} s: {first.url}")

        head, _ = sandbox.put_file(result.branch, path, _note(config.run_id, 2), f"docs: update the E2E note {config.run_id}", blob)
        say(f"pushed {head[:12]}")
        update = wait_for_review(sandbox, pull, head, same_comment=first.comment_id, **wait)
        result.update_s = update.seconds
        say(f"same comment updated for {head[:12]} after {update.seconds} s")
    except (E2EFailure, GitHubError) as exc:
        failure = str(exc)
    finally:
        _cleanup(sandbox, result, pull, created, say)
    if result.cleanup_errors:
        failure = "; ".join(filter(None, [failure, "cleanup failed: " + "; ".join(result.cleanup_errors)]))
    if failure:
        raise E2EFailure(failure, result)
    return result


def _cleanup(sandbox: Sandbox, result: Result, pull: int | None, created: bool, say: Say) -> None:
    """Close the PR and delete the branch; each attempted whatever happened before."""
    if pull is not None:
        try:
            sandbox.close_pull(pull)
            say(f"cleanup: closed PR #{pull}")
        except GitHubError as exc:
            result.cleanup_errors.append(f"closing PR #{pull}: {exc}")
    if created:
        try:
            sandbox.delete_branch(result.branch)
            say(f"cleanup: deleted {result.branch}")
        except GitHubError as exc:
            result.cleanup_errors.append(f"deleting {result.branch}: {exc}")


def _note(run_id: str, version: int) -> str:
    return (
        f"# AvivOps E2E note\n\nRun `{run_id}`, revision {version}.\n\n"
        "This file was written by the AvivOps end-to-end test. It holds no code.\n"
    )


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def summary(result: Result | None, error: str | None) -> str:
    """Markdown for the Actions job summary: links and timings only."""
    lines = ["### AvivOps E2E", "", f"**{'❌ failed' if error else '✅ passed'}**", ""]
    if error:
        lines += [f"- Error: {error}"]
    if result is not None:
        lines += [f"- Branch: `{result.branch}` (deleted)" if not result.cleanup_errors else f"- Branch: `{result.branch}`"]
        if result.pull_url:
            lines.append(f"- PR: {result.pull_url}")
        if result.comment_url:
            lines.append(f"- Comment: {result.comment_url}")
        if result.first_review_s is not None:
            lines.append(f"- First review: {result.first_review_s} s after the PR opened")
        if result.update_s is not None:
            lines.append(f"- Update in place: {result.update_s} s after the second push")
        if result.swept:
            lines.append(f"- Swept leftovers: {', '.join(result.swept)}")
    return "\n".join(lines) + "\n"


def main(
    env: Mapping[str, str] | None = None,
    argv: list[str] | None = None,
    *,
    github_transport: httpx.BaseTransport | None = None,
    service_transport: httpx.BaseTransport | None = None,
    sleep: Sleep = time.sleep,
) -> int:
    """The command line. The transports and `sleep` are for the offline tests."""
    env = os.environ if env is None else env
    argv = sys.argv[1:] if argv is None else argv
    if argv not in ([], ["--check-token"]):
        print("usage: run_e2e.py [--check-token]", file=sys.stderr)
        return 2
    try:
        config = Config.from_env(env)
    except ConfigError as exc:
        print(f"e2e: configuration error: {exc}", file=sys.stderr)
        return 2
    say: Say = lambda line: print(f"e2e: {line}", flush=True)  # noqa: E731
    if argv == ["--check-token"]:
        return check_token(config, github_transport=github_transport, sleep=sleep, say=say)
    result: Result | None = None
    error: str | None = None
    with (
        new_http_client(github_transport) as gh,
        httpx.Client(transport=service_transport, timeout=15.0, follow_redirects=False) as service,
    ):
        sandbox = Sandbox(gh, config.token, config.repo, sleep=sleep)
        try:
            result = run(config, sandbox, service, say=say, sleep=sleep)
        except E2EFailure as exc:
            result, error = exc.result, str(exc)
            say(f"FAILED: {error}")
        except GitHubError as exc:  # preflight passed, the sweep failed: nothing was created
            error = str(exc)
            say(f"FAILED: {error}")
    if path := env.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as out:
            out.write(summary(result, error))
    if error is None:
        say("passed")
    return 1 if error else 0


def check_token(
    config: Config, *, github_transport: httpx.BaseTransport | None, sleep: Sleep, say: Say
) -> int:
    """One free call: can the token read the test repository?"""
    with new_http_client(github_transport) as gh:
        try:
            Sandbox(gh, config.token, config.repo, sleep=sleep).default_branch()
        except GitHubError as exc:
            say(f"FAILED: the token can't read {config.repo} ({exc}); renew it (checklist G8)")
            return 1
    say(f"token check: {config.repo} readable")
    return 0


if __name__ == "__main__":
    sys.exit(main())
