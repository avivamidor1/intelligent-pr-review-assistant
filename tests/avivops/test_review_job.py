"""AvivOps M4.2: one review job against a fake GitHub and a fake engine. Offline, no LLM."""

from __future__ import annotations

import copy
import json
import logging
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import TEST_CLIENT_ID

from agent_workflow.schemas import ReviewOutput
from avivops.github_auth import InstallationTokenProvider
from avivops.github_http import new_http_client
from avivops.queue import ReviewJob
from avivops.render import parse_marker
from avivops.review_job import JobResult, ReviewRunner
from avivops.webhooks import ReviewTarget

FIXTURES = Path(__file__).parent / "fixtures" / "github"
PULL = json.loads((FIXTURES / "pallets_click_3924_pull.json").read_text())
PULL["state"] = "open"  # recorded after it was merged
FILES = json.loads((FIXTURES / "pallets_click_3924_files.json").read_text())

REPO = PULL["base"]["repo"]["full_name"]
REPO_ID = PULL["base"]["repo"]["id"]
NUMBER = PULL["number"]
HEAD = PULL["head"]["sha"]
BASE = PULL["base"]["sha"]
NEWER = "f" * 40
TREE = "e" * 40
INSTALLATION = 55501
OTHER_APP = "Iv23liSomeoneElse999"
TOKEN = "ghs_fake_installation_token_value"
PATCH_TEXT = FILES[0]["patch"].splitlines()[1]  # a line of PR content that must not be logged

NOW = 1_800_000_000.0


def make_job(head_sha: str = HEAD) -> ReviewJob:
    return ReviewJob.create(
        "delivery-1",
        ReviewTarget(
            installation_id=INSTALLATION,
            repo_id=REPO_ID,
            repo_full_name=REPO,
            owner_id=101,
            pr_number=NUMBER,
            head_sha=head_sha,
            action="synchronize",
        ),
    )


def comment(id: int, body: str, client_id: str | None = TEST_CLIENT_ID) -> dict[str, Any]:
    app = {"client_id": client_id, "slug": "avivops"} if client_id else None
    login = "avivops[bot]" if client_id == TEST_CLIENT_ID else "mallory"
    return {"id": id, "body": body, "user": {"login": login, "type": "Bot"}, "performed_via_github_app": app}


def our_marker(sha: str, failed: bool = False) -> str:
    return f"<!-- avivops:review v1 sha={sha}{' state=failed' if failed else ''} -->\n\nold review"


class FakeGitHub:
    """Just enough of GitHub for one job. `pulls` is served in order (the last one repeats),
    so a test can make the PR change between the first read and the stale check."""

    def __init__(self, pulls: list[dict] | None = None, comments: list[dict] | None = None) -> None:
        self.pulls = pulls or [PULL]
        self.files: list[dict] = FILES
        self.comments: list[dict] = copy.deepcopy(comments or [])
        self.tree = ["README.md", "AGENTS.md", "src/", "src/click/core.py"]
        self.texts = {"README.md": "# click\n", "AGENTS.md": "## Conventions\n- typed code\n"}
        self.status: dict[str, int] = {}  # path suffix → forced status
        self.requests: list[httpx.Request] = []
        self.created: list[str] = []
        self.updated: list[tuple[int, str]] = []
        self._pull_reads = 0
        self._next_id = 9000

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/access_tokens"):
            expires = datetime.fromtimestamp(NOW + 3600, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            return httpx.Response(201, json={"token": TOKEN, "expires_at": expires})
        self.requests.append(request)
        for suffix, status in self.status.items():
            if path.endswith(suffix):
                return httpx.Response(status, json={"message": "forced"})
        base = f"/repos/{REPO}"
        if path == f"{base}/pulls/{NUMBER}":
            pull = self.pulls[min(self._pull_reads, len(self.pulls) - 1)]
            self._pull_reads += 1
            return httpx.Response(200, json=pull)
        if path == f"{base}/pulls/{NUMBER}/files":
            return httpx.Response(200, json=self.files)
        if path == f"{base}/git/commits/{BASE}":
            return httpx.Response(200, json={"sha": BASE, "tree": {"sha": TREE}})
        if path == f"{base}/git/trees/{TREE}":
            entries = [
                {"path": p.rstrip("/"), "type": "tree" if p.endswith("/") else "blob"} for p in self.tree
            ]
            return httpx.Response(200, json={"tree": entries, "truncated": False})
        if path.startswith(f"{base}/contents/"):
            name = path.removeprefix(f"{base}/contents/")
            assert request.url.params["ref"] == BASE  # context only from the base commit
            if name in self.texts:
                return httpx.Response(200, content=self.texts[name].encode())
            return httpx.Response(404, json={"message": "Not Found"})
        if path == f"{base}/issues/{NUMBER}/comments" and request.method == "GET":
            return httpx.Response(200, json=self.comments)
        if path == f"{base}/issues/{NUMBER}/comments" and request.method == "POST":
            body = json.loads(request.content)["body"]
            self.created.append(body)
            self._next_id += 1
            made = comment(self._next_id, body)
            self.comments.append(made)
            return httpx.Response(201, json=made)
        if (found := re.fullmatch(rf"{base}/issues/comments/(\d+)", path)) and request.method == "PATCH":
            comment_id = int(found.group(1))
            body = json.loads(request.content)["body"]
            self.updated.append((comment_id, body))
            target = next(c for c in self.comments if c["id"] == comment_id)
            target["body"] = body
            return httpx.Response(200, json=target)
        raise AssertionError(f"unexpected request: {request.method} {path}")


def review_output(**overrides: Any) -> ReviewOutput:
    values = {
        "risk_level": "medium",
        "risk_reasoning": "Fake reasoning.",
        "architectural_impact": "Fake impact.",
        "review_focus_areas": ["src/click/core.py: fake concern"],
        "complexity_score": 6.0,
        "confidence": 0.7,
        "reasoning_trace": ["fake step"],
    }
    return ReviewOutput(**(values | overrides))


class FakeEngine:
    def __init__(self, result: Mapping[str, Any] | Exception | None = None, during: Callable[[], None] | None = None):
        self.result = result if result is not None else {"output": review_output(), "degraded": [], "fallback": False}
        self.during = during
        self.calls: list[dict[str, Any]] = []

    def __call__(self, graph_input: dict[str, Any]) -> Mapping[str, Any]:
        self.calls.append(graph_input)
        if self.during:
            self.during()
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def run(app_settings):
    """`run(github, engine, job=None, superseded=None, clock=None) -> JobResult`."""
    clients: list[httpx.Client] = []

    def go(github: FakeGitHub, engine: FakeEngine, *, job: ReviewJob | None = None,
           superseded: Callable[[], bool] = lambda: False, clock: Clock | None = None) -> JobResult:
        http = new_http_client(httpx.MockTransport(github))
        clients.append(http)
        tokens = InstallationTokenProvider(app_settings, http, clock=lambda: NOW)
        runner = ReviewRunner(
            http, tokens, app_client_id=TEST_CLIENT_ID, engine=engine, job_timeout_s=600,
            clock=clock or Clock(),
        )
        return runner(job or make_job(), superseded)

    yield go
    for http in clients:
        http.close()


def finished(caplog) -> logging.LogRecord:
    [record] = [r for r in caplog.records if r.getMessage() == "review job finished"]
    return record


# ---------------------------------------------------------------------------
# Posting
# ---------------------------------------------------------------------------


def test_first_review_creates_the_comment(run, caplog) -> None:
    github, engine = FakeGitHub(), FakeEngine()
    with caplog.at_level(logging.INFO, logger="avivops"):
        result = run(github, engine)
    assert result.outcome == "full" and result.risk_level == "medium"
    [body] = github.created
    assert parse_marker(body) == (HEAD, False)
    assert "Fake reasoning." in body
    assert "AGENTS.md" in body  # the context provenance
    assert result.comment_id == github.comments[-1]["id"]
    assert github.updated == []

    [graph_input] = engine.calls
    assert graph_input["raw_pr"]["head_commit"] == HEAD
    assert len(graph_input["raw_pr"]["changed_files"]) == len(FILES)
    assert "typed code" in graph_input["project_context"]  # AGENTS.md from the base commit

    record = finished(caplog)
    assert (record.outcome, record.comment_id, record.pr, record.head_sha) == ("full", result.comment_id, NUMBER, HEAD)
    assert record.levelno == logging.INFO and isinstance(record.duration_ms, int)


def test_a_new_commit_updates_our_comment(run) -> None:
    github = FakeGitHub(comments=[comment(11, "LGTM", client_id=None), comment(12, our_marker(NEWER))])
    result = run(github, FakeEngine())
    assert result.outcome == "full"
    assert github.created == []
    [(comment_id, body)] = github.updated
    assert comment_id == 12 and parse_marker(body) == (HEAD, False)


def test_a_look_alike_by_someone_else_is_never_edited(run) -> None:
    fake = [comment(21, our_marker(NEWER), client_id=None), comment(22, our_marker(HEAD), client_id=OTHER_APP)]
    github = FakeGitHub(comments=fake)
    result = run(github, FakeEngine())
    assert result.outcome == "full"  # their "already reviewed" marker doesn't count either
    assert github.updated == []
    assert len(github.created) == 1


def test_several_of_ours_updates_the_oldest(run, caplog) -> None:
    github = FakeGitHub(comments=[comment(31, our_marker(NEWER)), comment(32, our_marker(NEWER))])
    with caplog.at_level(logging.INFO, logger="avivops"):
        run(github, FakeEngine())
    assert [c for c, _ in github.updated] == [31]
    assert any(r.getMessage().startswith("several AvivOps comments") for r in caplog.records)


@pytest.mark.parametrize(
    ("result", "outcome", "warning"),
    [
        ({"output": review_output(), "degraded": ["risk_agent"], "fallback": False}, "degraded", "Degraded review"),
        ({"output": review_output(), "degraded": ["synthesize"], "fallback": True}, "fallback", "rule-based fallback"),
    ],
)
def test_degraded_and_fallback_reviews_are_posted(run, caplog, result, outcome, warning) -> None:
    github = FakeGitHub()
    with caplog.at_level(logging.INFO, logger="avivops"):
        assert run(github, FakeEngine(result)).outcome == outcome
    assert warning in github.created[0]
    record = finished(caplog)
    assert record.levelno == logging.WARNING and record.degraded == result["degraded"]


# ---------------------------------------------------------------------------
# Skips (nothing paid for, nothing posted)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"state": "closed"}, "pr_closed"),
        ({"draft": True}, "draft"),
        ({"head": {**PULL["head"], "sha": NEWER}}, "stale"),
        ({"base": {**PULL["base"], "repo": {**PULL["base"]["repo"], "id": 1}}}, "repository_mismatch"),
    ],
)
def test_pr_not_reviewable_now_is_skipped(run, change, reason) -> None:
    github, engine = FakeGitHub(pulls=[PULL | change]), FakeEngine()
    result = run(github, engine)
    assert (result.outcome, result.reason) == ("skipped", reason)
    assert engine.calls == [] and github.created == [] and github.updated == []


def test_an_already_reviewed_commit_is_skipped(run) -> None:
    github, engine = FakeGitHub(comments=[comment(41, our_marker(HEAD))]), FakeEngine()
    assert run(github, engine) == JobResult(outcome="skipped", reason="already_reviewed")
    assert engine.calls == [] and github.updated == []


def test_a_failure_notice_does_not_block_a_retry(run) -> None:
    github, engine = FakeGitHub(comments=[comment(42, our_marker(HEAD, failed=True))]), FakeEngine()
    assert run(github, engine).outcome == "full"
    [(comment_id, body)] = github.updated
    assert comment_id == 42 and parse_marker(body) == (HEAD, False)


def test_superseded_before_the_engine_costs_nothing(run) -> None:
    github, engine = FakeGitHub(), FakeEngine()
    result = run(github, engine, superseded=lambda: True)
    assert (result.outcome, result.reason) == ("skipped", "superseded")
    assert engine.calls == [] and github.created == []


def test_superseded_during_the_engine_posts_nothing(run) -> None:
    flag = {"set": False}
    engine = FakeEngine(during=lambda: flag.update(set=True))
    github = FakeGitHub()
    result = run(github, engine, superseded=lambda: flag["set"])
    assert (result.outcome, result.reason) == ("skipped", "superseded")
    assert len(engine.calls) == 1 and github.created == []


@pytest.mark.parametrize(
    ("later", "reason"),
    [({"head": {**PULL["head"], "sha": NEWER}}, "stale"), ({"state": "closed"}, "pr_closed")],
)
def test_pr_changed_during_the_review_posts_nothing(run, later, reason) -> None:
    github = FakeGitHub(pulls=[PULL, PULL | later])
    result = run(github, FakeEngine())
    assert (result.outcome, result.reason) == ("skipped", reason)
    assert github.created == [] and github.updated == []


# ---------------------------------------------------------------------------
# Failures (architecture §8)
# ---------------------------------------------------------------------------


def test_engine_failure_posts_the_failure_notice(run, caplog) -> None:
    job = make_job()
    github = FakeGitHub(comments=[comment(51, our_marker(NEWER))])
    engine = FakeEngine(RuntimeError(f"401 invalid x-api-key; diff: {PATCH_TEXT}"))
    with caplog.at_level(logging.INFO, logger="avivops"):
        result = run(github, engine, job=job)
    assert (result.outcome, result.comment_id) == ("fatal", 51)
    [(_, body)] = github.updated
    assert parse_marker(body) == (HEAD, True)
    assert job.job_id in body and "invalid x-api-key" not in body
    [failed] = [r for r in caplog.records if r.getMessage() == "review engine failed"]
    assert failed.error_type == "RuntimeError" and failed.stack and failed.exc_info is None
    assert finished(caplog).levelno == logging.ERROR
    _assert_clean(caplog)


def test_engine_without_a_review_is_fatal(run) -> None:
    github = FakeGitHub()
    result = run(github, FakeEngine({"output": None, "degraded": [], "fallback": False}))
    assert result.outcome == "fatal"
    assert parse_marker(github.created[0]) == (HEAD, True)


def test_pr_gone_is_skipped(run) -> None:
    github, engine = FakeGitHub(), FakeEngine()
    github.status[f"/pulls/{NUMBER}"] = 404
    result = run(github, engine)
    assert (result.outcome, result.reason) == ("skipped", "not_found")
    assert engine.calls == []


def test_github_error_posts_nothing(run, caplog) -> None:
    github, engine = FakeGitHub(), FakeEngine()
    github.status[f"/pulls/{NUMBER}/files"] = 422
    with caplog.at_level(logging.INFO, logger="avivops"):
        result = run(github, engine)
    assert (result.outcome, result.reason) == ("github_error", "GitHubAPIError")
    assert engine.calls == [] and github.created == []
    record = finished(caplog)
    assert (record.status, record.method) == (422, "GET")
    assert record.levelno == logging.ERROR


def test_github_error_listing_comments_stops_before_the_engine(run) -> None:
    github = FakeGitHub()
    github.status[f"/issues/{NUMBER}/comments"] = 403  # a plain 403: not a rate limit
    engine = FakeEngine()
    assert run(github, engine).outcome == "github_error"
    assert engine.calls == []


def test_github_error_while_posting(run) -> None:
    github = FakeGitHub(comments=[comment(71, our_marker(NEWER))])
    github.status["/issues/comments/71"] = 422
    engine = FakeEngine()
    result = run(github, engine)
    assert (result.outcome, result.reason) == ("github_error", "GitHubAPIError")
    assert len(engine.calls) == 1  # the review was made, then lost (§8; the next push retries)
    assert github.requests[-1].method == "PATCH"


def test_pr_without_files_is_an_adapter_error(run, caplog) -> None:
    github, engine = FakeGitHub(), FakeEngine()
    github.files = []
    with caplog.at_level(logging.INFO, logger="avivops"):
        result = run(github, engine)
    assert (result.outcome, result.reason) == ("adapter_error", "unexpected_github_data")
    assert engine.calls == [] and github.created == []
    assert finished(caplog).error_type == "AdapterError"


def test_deadline_passed_stops_before_the_engine(run) -> None:
    clock = Clock()
    github = FakeGitHub()
    original = github.__call__

    def slow_github(request: httpx.Request) -> httpx.Response:
        clock.now += 301  # two calls and the 600 s budget is gone
        return original(request)

    engine = FakeEngine()
    result = run(slow_github, engine, clock=clock)  # type: ignore[arg-type]
    assert (result.outcome, result.reason) == ("timeout", "job_timeout")
    assert engine.calls == [] and github.created == []


# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------


def _assert_clean(caplog) -> None:
    """No record carries the token, the key, the PR's text or the rendered comment."""
    forbidden = [TOKEN, PULL["title"], PATCH_TEXT, "Fake reasoning.", "BEGIN RSA"]
    for record in caplog.records:
        text = record.getMessage() + " " + " ".join(str(v) for v in vars(record).values())
        for value in forbidden:
            assert value not in text, f"{value[:20]!r} leaked into {record.getMessage()!r}"


def test_logs_hold_metadata_only(run, caplog) -> None:
    with caplog.at_level(logging.DEBUG, logger="avivops"):
        run(FakeGitHub(comments=[comment(61, our_marker(NEWER))]), FakeEngine())
    assert finished(caplog).outcome == "full"
    _assert_clean(caplog)
