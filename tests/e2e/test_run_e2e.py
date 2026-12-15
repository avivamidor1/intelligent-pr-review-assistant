"""AvivOps M9.1: the E2E runner's logic, offline.

docs/avivops/phase-1/13-m9-plan.md, decisions 1–2. `run_e2e.py` runs against a fake GitHub
(`httpx.MockTransport`) that keeps a small repository state and plays the service's part: some
polls after a commit, it posts or updates "our" App comment for that commit, in the way a test
asks (a clean review, a failure notice, a degraded review, a new comment, nothing). The service's
own endpoints are a second fake. Nothing reaches the network, and no test sleeps.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import run_e2e
from run_e2e import BRANCH_PREFIX, Config, ConfigError, E2EFailure, Sandbox

from avivops.render import marker

APP = "Iv23testclientid"
REPO = "owner/sandbox"
TOKEN = "github_pat_TESTTOKEN_0123456789"
SERVICE = "https://avivops.test"
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
API = "/repos/" + REPO


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


@dataclass
class FakeGitHub:
    """A repository on api.github.com, reduced to what the runner calls."""

    mode: str = "review"  # review | failed | degraded | new_comment | replace | none
    review_after_polls: int = 1
    refs: dict[str, str] = field(default_factory=lambda: {"main": "a" * 40})
    commit_dates: dict[str, datetime] = field(default_factory=dict)
    pulls: dict[int, dict[str, Any]] = field(default_factory=dict)
    comments: list[dict[str, Any]] = field(default_factory=list)
    fail: dict[tuple[str, str], int] = field(default_factory=dict)  # (method, path suffix) → status
    calls: list[tuple[str, str]] = field(default_factory=list)
    auth: set[str] = field(default_factory=set)
    files: dict[str, str] = field(default_factory=dict)
    _pending: str | None = None
    _polls: int = 0
    _sha: int = 0
    _next_comment: int = 1000

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        self.calls.append((method, path))
        self.auth.add(request.headers.get("authorization", ""))
        for (m, suffix), status in self.fail.items():
            if m == method and path.endswith(suffix):
                return httpx.Response(status, json={"message": "fail"})
        body = json.loads(request.content) if request.content else {}
        assert path.startswith(API), path
        sub = path[len(API):]

        if method == "GET" and sub == "":
            return httpx.Response(200, json={"default_branch": "main"})
        if method == "GET" and sub.startswith("/git/ref/heads/"):
            name = sub.removeprefix("/git/ref/heads/")
            return httpx.Response(200, json={"object": {"sha": self.refs[name]}}) if name in self.refs else httpx.Response(404)
        if method == "GET" and sub.startswith("/git/matching-refs/heads/"):
            prefix = sub.removeprefix("/git/matching-refs/heads/")
            return httpx.Response(200, json=[
                {"ref": f"refs/heads/{n}", "object": {"sha": s}} for n, s in self.refs.items() if n.startswith(prefix)
            ])
        if method == "GET" and sub.startswith("/git/commits/"):
            sha = sub.removeprefix("/git/commits/")
            date = self.commit_dates.get(sha, NOW)
            return httpx.Response(200, json={"committer": {"date": date.strftime("%Y-%m-%dT%H:%M:%SZ")}})
        if method == "POST" and sub == "/git/refs":
            name = body["ref"].removeprefix("refs/heads/")
            if name in self.refs:
                return httpx.Response(422)
            self.refs[name] = body["sha"]
            return httpx.Response(201, json={})
        if method == "DELETE" and sub.startswith("/git/refs/heads/"):
            name = sub.removeprefix("/git/refs/heads/")
            if name not in self.refs:
                return httpx.Response(422, json={"message": "Reference does not exist"})
            del self.refs[name]
            return httpx.Response(204)
        if method == "PUT" and sub.startswith("/contents/"):
            file = sub.removeprefix("/contents/")
            assert (file in self.files) == ("sha" in body), "a replace must name the blob, a create mustn't"
            self._sha += 1
            sha = f"{self._sha:040x}"
            self.refs[body["branch"]] = sha
            self.files[file] = f"blob{self._sha}"
            self._pending, self._polls = sha, 0
            return httpx.Response(200, json={"commit": {"sha": sha}, "content": {"sha": self.files[file]}})
        if method == "POST" and sub == "/pulls":
            number = len(self.pulls) + 7
            self.pulls[number] = {"head": body["head"], "state": "open", "draft": body["draft"], "base": body["base"]}
            return httpx.Response(201, json={"number": number, "html_url": f"https://github.com/{REPO}/pull/{number}"})
        if method == "GET" and sub == "/pulls":
            head = request.url.params["head"].split(":", 1)[1]
            return httpx.Response(200, json=[
                {"number": n} for n, p in self.pulls.items() if p["head"] == head and p["state"] == "open"
            ])
        if method == "PATCH" and sub.startswith("/pulls/"):
            self.pulls[int(sub.removeprefix("/pulls/"))]["state"] = body["state"]
            return httpx.Response(200, json={})
        if method == "GET" and sub.endswith("/comments"):
            self._service_step()
            return httpx.Response(200, json=self.comments)
        raise AssertionError(f"unexpected call {method} {path}")

    def _service_step(self) -> None:
        """What the deployed service would have done by now."""
        if self._pending is None or self.mode == "none":
            return
        self._polls += 1
        if self._polls < self.review_after_polls:
            return
        sha, self._pending = self._pending, None
        if self.mode == "failed":
            body = marker(sha, failed=True) + "\n\n## AvivOps review\n\n> ⚠️ **AvivOps could not review this commit.**\n"
        elif self.mode == "degraded":
            body = marker(sha) + "\n\n## AvivOps review\n\n> ⚠️ **Degraded review:** the risk analysis failed.\n"
        else:
            body = marker(sha) + "\n\n## AvivOps review\n\n**Risk: 🟢 Low**\n"
        ours = [c for c in self.comments if c["performed_via_github_app"]]
        if ours and self.mode == "replace":
            self.comments.remove(ours[0])
            ours = []
        if ours and self.mode != "new_comment":
            ours[0]["body"] = body
        else:
            self._next_comment += 1
            self.comments.append(app_comment(self._next_comment, body))

    def open_pulls(self) -> list[int]:
        return [n for n, p in self.pulls.items() if p["state"] == "open"]

    def writes(self) -> list[tuple[str, str]]:
        return [(m, p) for m, p in self.calls if m != "GET"]


def app_comment(comment_id: int, body: str, client_id: str = APP) -> dict[str, Any]:
    return {
        "id": comment_id,
        "html_url": f"https://github.com/{REPO}/pull/7#issuecomment-{comment_id}",
        "body": body,
        "performed_via_github_app": {"client_id": client_id, "slug": "avivops"},
    }


def service_transport(health: int = 200, health_body: Any = None, webhook: int = 401) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "avivops.test"
        if request.url.path == "/healthz":
            return httpx.Response(health, json=health_body if health_body is not None else {"status": "ok"})
        if request.url.path == "/webhooks/github":
            assert "x-hub-signature-256" not in request.headers
            return httpx.Response(webhook)
        raise AssertionError(request.url)

    return httpx.MockTransport(handle)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


def config(**overrides: Any) -> Config:
    values = dict(repo=REPO, app_client_id=APP, service_url=SERVICE, run_id="42", token=TOKEN, review_timeout_s=60.0, poll_s=5.0)
    return Config(**(values | overrides))


def run(gh: FakeGitHub, *, service: httpx.MockTransport | None = None, lines: list[str] | None = None, **overrides: Any):
    clock = FakeClock()
    sandbox = Sandbox(httpx.Client(transport=gh.transport()), TOKEN, REPO, sleep=clock.sleep)
    with httpx.Client(transport=service or service_transport()) as svc:
        return run_e2e.run(
            config(**overrides), sandbox, svc,
            say=(lines.append if lines is not None else lambda _: None),
            clock=clock, sleep=clock.sleep, now=lambda: NOW,
        )


def e2e_branches(gh: FakeGitHub) -> list[str]:
    return [n for n in gh.refs if n.startswith(BRANCH_PREFIX)]


# ---------------------------------------------------------------------------
# The happy path
# ---------------------------------------------------------------------------


def test_a_run_opens_a_pr_waits_for_both_reviews_and_cleans_up() -> None:
    gh = FakeGitHub(review_after_polls=3)
    lines: list[str] = []
    result = run(gh, lines=lines)

    assert result.branch == f"{BRANCH_PREFIX}20261215-120000-42"
    assert result.pull_url == f"https://github.com/{REPO}/pull/7"
    assert result.comment_url and result.comment_url.endswith("#issuecomment-1001")
    assert result.first_review_s == 10.0 and result.update_s == 10.0  # two 5 s polls each
    assert result.cleanup_errors == [] and result.swept == []
    # One comment, updated in place for the second commit.
    assert len(gh.comments) == 1 and gh.comments[0]["body"].startswith(marker(f"{2:040x}"))
    # The PR was a non-draft against the default branch, and is closed; the branch is gone.
    assert gh.pulls[7] == {"head": result.branch, "state": "closed", "draft": False, "base": "main"}
    assert e2e_branches(gh) == [] and gh.refs["main"] == "a" * 40
    assert list(gh.files) == ["e2e/20261215-120000-42.md"]
    assert any("same comment updated" in line for line in lines)


def test_every_github_call_uses_the_token_and_writes_only_to_its_own_branch() -> None:
    gh = FakeGitHub()
    run(gh)
    assert gh.auth == {f"Bearer {TOKEN}"}
    for method, path in gh.writes():
        assert path.startswith(API)
        if "/git/refs" in path and method == "DELETE":
            assert path.endswith(f"/git/refs/heads/{BRANCH_PREFIX}20261215-120000-42")


def test_a_stale_comment_from_the_first_commit_keeps_it_waiting() -> None:
    gh = FakeGitHub(review_after_polls=4)
    result = run(gh)
    assert result.update_s == 15.0  # the first commit's comment was seen three times, then updated


# ---------------------------------------------------------------------------
# Preflight: nothing is created when it fails
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("service", "expected"),
    [
        (service_transport(health=503), "GET /healthz answered 503"),
        (service_transport(health_body={"status": "draining"}), "GET /healthz answered 200"),
        (service_transport(webhook=202), "unsigned webhook got 202, expected 401"),
    ],
)
def test_preflight_failures_create_nothing(service: httpx.MockTransport, expected: str) -> None:
    gh = FakeGitHub()
    with pytest.raises(E2EFailure, match=expected) as info:
        run(gh, service=service)
    assert info.value.result is None
    assert gh.writes() == []


def test_an_unreachable_service_fails_preflight() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    gh = FakeGitHub()
    with pytest.raises(E2EFailure, match="didn't answer .*ConnectError.*is the workload live"):
        run(gh, service=httpx.MockTransport(refuse))
    assert gh.calls == []


def test_a_token_that_cant_read_the_repository_fails_preflight() -> None:
    gh = FakeGitHub(fail={("GET", API): 404})
    with pytest.raises(E2EFailure, match="token can't read the test repository"):
        run(gh)
    assert gh.writes() == []


# ---------------------------------------------------------------------------
# Review failures: the run fails, and cleans up
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("failed", "posted a failure notice"),
        ("degraded", "degraded or a fallback"),
    ],
)
def test_a_review_that_isnt_clean_fails_the_run(mode: str, expected: str) -> None:
    gh = FakeGitHub(mode=mode)
    with pytest.raises(E2EFailure, match=expected) as info:
        run(gh)
    assert info.value.result is not None and info.value.result.pull_url
    assert gh.open_pulls() == [] and e2e_branches(gh) == []


def test_a_fallback_review_fails_the_run() -> None:
    gh = FakeGitHub()
    sha = f"{1:040x}"
    gh.comments.append(app_comment(5, marker(sha) + "\n\n## AvivOps review\n\n> ⚠️ **This is a rule-based fallback review.**\n"))
    gh.mode = "none"
    with pytest.raises(E2EFailure, match="degraded or a fallback"):
        run(gh)


def test_no_review_times_out_and_cleans_up() -> None:
    gh = FakeGitHub(mode="none")
    with pytest.raises(E2EFailure, match=r"no review for 0{12} after 60 s \(no AvivOps comment yet\)"):
        run(gh)
    assert gh.open_pulls() == [] and e2e_branches(gh) == []


def test_a_new_comment_instead_of_an_update_fails() -> None:
    gh = FakeGitHub(mode="new_comment")
    with pytest.raises(E2EFailure, match="2 AvivOps comments on the PR, expected one"):
        run(gh)
    assert gh.open_pulls() == [] and e2e_branches(gh) == []


def test_a_comment_replaced_by_a_new_one_fails() -> None:
    gh = FakeGitHub(mode="replace")
    with pytest.raises(E2EFailure, match=r"the AvivOps comment changed \(1001 → 1002\)"):
        run(gh)
    assert gh.open_pulls() == [] and e2e_branches(gh) == []


def test_two_app_comments_fail() -> None:
    gh = FakeGitHub(mode="none")
    gh.comments += [app_comment(1, marker("b" * 40)), app_comment(2, marker("c" * 40))]
    with pytest.raises(E2EFailure, match="2 AvivOps comments on the PR, expected one"):
        run(gh)


def test_a_marker_typed_by_someone_else_is_ignored() -> None:
    gh = FakeGitHub(mode="none")
    forged = app_comment(3, marker(f"{1:040x}") + "\n\nlooks like a review", client_id="Iv23someoneelse")
    forged_user = {**app_comment(4, marker(f"{1:040x}")), "performed_via_github_app": None}
    gh.comments += [forged, forged_user]
    with pytest.raises(E2EFailure, match="no review for"):
        run(gh)


def test_a_github_error_mid_run_still_deletes_the_branch() -> None:
    gh = FakeGitHub(fail={("POST", "/pulls"): 422})
    with pytest.raises(E2EFailure, match="POST .*/pulls: HTTP 422") as info:
        run(gh)
    assert info.value.result is not None and info.value.result.pull_url is None
    assert e2e_branches(gh) == [] and gh.pulls == {}


def test_a_failed_cleanup_fails_an_otherwise_passing_run_and_still_tries_the_branch() -> None:
    gh = FakeGitHub(fail={("PATCH", "/pulls/7"): 403})
    with pytest.raises(E2EFailure, match=r"cleanup failed: closing PR #7: .*HTTP 403") as info:
        run(gh)
    assert info.value.result is not None and info.value.result.update_s is not None  # the test itself passed
    assert e2e_branches(gh) == []


def test_a_test_failure_and_a_cleanup_failure_are_both_reported() -> None:
    gh = FakeGitHub(mode="failed", fail={("DELETE", "-42"): 403})
    with pytest.raises(E2EFailure, match=r"failure notice.*; cleanup failed: deleting avivops-e2e/"):
        run(gh)
    assert gh.open_pulls() == []


def test_deleting_a_branch_thats_already_gone_is_fine() -> None:
    gh = FakeGitHub()
    sandbox = Sandbox(httpx.Client(transport=gh.transport()), TOKEN, REPO, sleep=lambda _: None)
    sandbox.delete_branch(f"{BRANCH_PREFIX}gone")  # 422 "Reference does not exist"
    gh.fail[("DELETE", "/gone2")] = 404
    sandbox.delete_branch(f"{BRANCH_PREFIX}gone2")


# ---------------------------------------------------------------------------
# Sweeping leftovers
# ---------------------------------------------------------------------------


def test_the_sweep_removes_only_old_e2e_branches() -> None:
    gh = FakeGitHub()
    gh.refs |= {f"{BRANCH_PREFIX}old": "d" * 40, f"{BRANCH_PREFIX}fresh": "e" * 40, "m4-e2e": "f" * 40, "test-pr": "9" * 40}
    gh.commit_dates = {"d" * 40: NOW - timedelta(hours=3), "e" * 40: NOW - timedelta(minutes=10), "f" * 40: NOW - timedelta(days=9)}
    gh.pulls[1] = {"head": f"{BRANCH_PREFIX}old", "state": "open", "draft": False, "base": "main"}
    gh.pulls[2] = {"head": "test-pr", "state": "open", "draft": False, "base": "main"}

    lines: list[str] = []
    result = run(gh, lines=lines)

    assert result.swept == [f"{BRANCH_PREFIX}old"]
    assert set(gh.refs) == {"main", f"{BRANCH_PREFIX}fresh", "m4-e2e", "test-pr"}
    assert gh.pulls[1]["state"] == "closed" and gh.pulls[2]["state"] == "open"
    assert f"swept a leftover branch: {BRANCH_PREFIX}old" in lines


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

ENV = {"E2E_REPO": REPO, "E2E_APP_CLIENT_ID": APP, "AVIVOPS_URL": SERVICE + "/", "E2E_GITHUB_TOKEN": TOKEN}


def test_config_from_the_environment() -> None:
    c = Config.from_env(ENV | {"GITHUB_RUN_ID": "123456", "E2E_REVIEW_TIMEOUT_S": "120"})
    assert (c.repo, c.service_url, c.run_id, c.token, c.review_timeout_s, c.poll_s) == (REPO, SERVICE, "123456", TOKEN, 120.0, 5.0)
    assert TOKEN not in repr(c)
    assert Config.from_env(ENV).run_id  # random when not given


def test_the_token_from_a_file(tmp_path: Any) -> None:
    file = tmp_path / "token"
    file.write_text(TOKEN + "\n")
    env = {k: v for k, v in ENV.items() if k != "E2E_GITHUB_TOKEN"} | {"E2E_GITHUB_TOKEN_FILE": str(file)}
    assert Config.from_env(env).token == TOKEN


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"E2E_REPO": ""}, "E2E_REPO is not set"),
        ({"E2E_REPO": "no-slash"}, "owner/name"),
        ({"AVIVOPS_URL": "http://api.avivops.com"}, "https://"),
        ({"E2E_APP_CLIENT_ID": " "}, "E2E_APP_CLIENT_ID is not set"),
        ({"E2E_GITHUB_TOKEN": ""}, "is not set"),
        ({"E2E_GITHUB_TOKEN_FILE": "/nonexistent/token"}, "not both"),
        ({"E2E_GITHUB_TOKEN": "two words"}, "whitespace"),
        ({"E2E_REVIEW_TIMEOUT_S": "0"}, "positive"),
        ({"E2E_POLL_S": "soon"}, "a number"),
        ({"E2E_RUN_ID": "../x"}, "E2E_RUN_ID"),
    ],
)
def test_bad_configuration(change: dict[str, str], expected: str) -> None:
    with pytest.raises(ConfigError, match=expected):
        Config.from_env(ENV | change)


def test_an_unreadable_token_file_names_no_path_content() -> None:
    env = {k: v for k, v in ENV.items() if k != "E2E_GITHUB_TOKEN"} | {"E2E_GITHUB_TOKEN_FILE": "/nonexistent/token"}
    with pytest.raises(ConfigError, match=r"can't be read \(FileNotFoundError\)"):
        Config.from_env(env)


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------


def test_main_passes_and_writes_a_summary_without_the_token(tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    summary = tmp_path / "summary.md"
    gh = FakeGitHub()
    code = run_e2e.main(
        ENV | {"GITHUB_STEP_SUMMARY": str(summary), "E2E_RUN_ID": "7"}, [],
        github_transport=gh.transport(), service_transport=service_transport(), sleep=lambda _: None,
    )
    out = capsys.readouterr()
    text = summary.read_text()
    assert code == 0
    assert "e2e: passed" in out.out and "✅ passed" in text and f"https://github.com/{REPO}/pull/7" in text
    assert TOKEN not in out.out + out.err + text


def test_main_fails_with_the_pr_link_in_the_summary(tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    summary = tmp_path / "summary.md"
    gh = FakeGitHub(mode="failed")
    code = run_e2e.main(
        ENV | {"GITHUB_STEP_SUMMARY": str(summary)}, [],
        github_transport=gh.transport(), service_transport=service_transport(), sleep=lambda _: None,
    )
    out = capsys.readouterr()
    text = summary.read_text()
    assert code == 1
    assert "e2e: FAILED: the service posted a failure notice" in out.out
    assert "❌ failed" in text and "/pull/7" in text
    assert TOKEN not in out.out + out.err + text
    assert gh.open_pulls() == []


def test_main_rejects_bad_configuration_before_any_call(capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGitHub()
    assert run_e2e.main({}, [], github_transport=gh.transport(), service_transport=service_transport()) == 2
    assert "configuration error: E2E_REPO is not set" in capsys.readouterr().err
    assert gh.calls == []


def test_check_token_reads_the_repository_only(capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGitHub()

    def no_service(request: httpx.Request) -> httpx.Response:
        raise AssertionError("--check-token must not call the service")

    code = run_e2e.main(
        ENV, ["--check-token"], github_transport=gh.transport(), service_transport=httpx.MockTransport(no_service),
    )
    assert code == 0
    assert gh.calls == [("GET", API)]
    assert f"e2e: token check: {REPO} readable" in capsys.readouterr().out


def test_check_token_fails_on_a_rejected_token(capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGitHub(fail={("GET", API): 401})
    assert run_e2e.main(ENV, ["--check-token"], github_transport=gh.transport()) == 1
    out = capsys.readouterr().out
    assert "HTTP 401" in out and "renew it (checklist G8)" in out and TOKEN not in out
    assert gh.writes() == []


def test_unknown_arguments_are_rejected_before_any_call(capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGitHub()
    assert run_e2e.main(ENV, ["--check"], github_transport=gh.transport()) == 2
    assert "usage: run_e2e.py [--check-token]" in capsys.readouterr().err
    assert gh.calls == []


def test_the_runner_isnt_collected_by_pytest() -> None:
    """Its name doesn't start with test_, so an ordinary `pytest` run never makes paid calls."""
    assert not run_e2e.__file__.rsplit("/", 1)[-1].startswith("test_")
