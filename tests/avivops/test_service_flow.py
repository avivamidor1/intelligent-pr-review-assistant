"""AvivOps M4.3: the whole service, webhook → worker queue → review job → PR comment.

Runs the real app, the real `WorkerQueue` and the real `ReviewRunner`, with a fake GitHub
(`httpx.MockTransport`) and a fake engine at the edges. Offline: no LLM, no network.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import TEST_CLIENT_ID, TEST_SECRET, SignedRequest
from fastapi.testclient import TestClient
from test_review_job import (
    HEAD,
    NEWER,
    NUMBER,
    PATCH_TEXT,
    PULL,
    REPO,
    REPO_ID,
    TOKEN,
    FakeEngine,
    FakeGitHub,
    comment,
    our_marker,
)

from avivops.app import create_app
from avivops.queue import WorkerQueue
from avivops.render import parse_marker
from avivops.settings import Settings, SettingsError

WEBHOOKS = Path(__file__).parent / "fixtures" / "webhooks"
URL = "/webhooks/github"
WAIT = 5.0
THIRD = "c" * 40


def _settings(**overrides: Any) -> Settings:
    return Settings(webhook_secret=TEST_SECRET, allowed_account_ids=frozenset({101}), **overrides)


def pull_at(sha: str, **changes: Any) -> dict[str, Any]:
    return PULL | {"head": {**PULL["head"], "sha": sha}} | changes


def event(action: str, sha: str) -> dict[str, Any]:
    """A signed-able `pull_request` delivery for the recorded click PR, at commit `sha`."""
    payload = json.loads((WEBHOOKS / "pull_request.opened.json").read_text())
    payload["action"] = action
    payload["number"] = NUMBER
    payload["repository"] |= {"id": REPO_ID, "full_name": REPO}
    payload["pull_request"]["number"] = NUMBER
    payload["pull_request"]["head"]["sha"] = sha
    return payload


class Service:
    def __init__(self, client: TestClient, github: FakeGitHub, engine: FakeEngine, signed: SignedRequest) -> None:
        self.client, self.github, self.engine, self._signed = client, github, engine, signed
        self._deliveries = 0

    @property
    def queue(self) -> WorkerQueue:
        return self.client.app.state.queue

    def send(self, action: str, sha: str) -> httpx.Response:
        self._deliveries += 1
        body, headers = self._signed(event(action, sha), delivery_id=f"delivery-{self._deliveries}")
        return self.client.post(URL, content=body, headers=headers)

    def idle(self) -> None:
        assert self.queue.wait_until_idle(WAIT), "the queue never went idle"


@pytest.fixture
def records() -> Iterator[list[logging.LogRecord]]:
    """Every `avivops` log record (the app's logger doesn't propagate to pytest's handler)."""
    captured: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record)

    handler = Keep(level=logging.DEBUG)
    logger = logging.getLogger("avivops")
    logger.addHandler(handler)
    yield captured
    logger.removeHandler(handler)


@pytest.fixture
def service(app_settings, signed: SignedRequest, records) -> Iterator:
    """`service(github=None, engine=None, **settings) -> Service`, running until the test ends."""
    stack: list[TestClient] = []

    def start(github: FakeGitHub | None = None, engine: FakeEngine | None = None, **overrides: Any) -> Service:
        github = github or FakeGitHub()
        engine = engine or FakeEngine()
        app = create_app(
            _settings(**overrides),
            app_settings=app_settings,
            engine=engine,
            transport=httpx.MockTransport(github),
            env={},
        )
        client = TestClient(app)
        client.__enter__()
        stack.append(client)
        return Service(client, github, engine, signed)

    yield start
    for client in stack:
        client.__exit__(None, None, None)


# ---------------------------------------------------------------------------
# The product loop (M4 acceptance criteria 1–5)
# ---------------------------------------------------------------------------


def test_opened_then_pushed_keeps_one_comment(service) -> None:
    svc = service()
    assert isinstance(svc.queue, WorkerQueue)

    assert svc.send("opened", HEAD).status_code == 202
    svc.idle()
    [created] = svc.github.created
    assert parse_marker(created) == (HEAD, False)
    comment_id = svc.github.comments[-1]["id"]

    svc.github.pulls = [pull_at(NEWER)]
    assert svc.send("synchronize", NEWER).status_code == 202
    svc.idle()
    assert len(svc.github.created) == 1  # still one comment
    [(updated_id, body)] = svc.github.updated
    assert updated_id == comment_id and parse_marker(body) == (NEWER, False)
    assert len(svc.engine.calls) == 2


def test_rapid_pushes_review_only_the_latest_commit(service) -> None:
    started, release = threading.Event(), threading.Event()

    def hold_first_review() -> None:
        if not started.is_set():
            started.set()
            assert release.wait(WAIT)

    svc = service(engine=FakeEngine(during=hold_first_review), workers=2)
    svc.github.pulls = [pull_at(HEAD)]
    svc.send("opened", HEAD)
    assert started.wait(WAIT)  # the first review is inside the engine

    svc.github.pulls = [pull_at(THIRD)]  # two pushes land while it runs
    svc.send("synchronize", NEWER)
    svc.send("synchronize", THIRD)  # replaces the waiting NEWER job
    assert (svc.queue.running, svc.queue.waiting) == (1, 1)
    release.set()
    svc.idle()

    heads = [call["raw_pr"]["head_commit"] for call in svc.engine.calls]
    assert heads == [HEAD, THIRD]  # NEWER never reviewed (coalesced), HEAD's result dropped
    [created] = svc.github.created
    assert parse_marker(created) == (THIRD, False)
    assert svc.github.updated == []


def test_engine_failure_posts_the_failure_notice(service, records) -> None:
    svc = service(engine=FakeEngine(RuntimeError(f"401 invalid x-api-key {PATCH_TEXT}")))
    svc.send("opened", HEAD)
    svc.idle()
    [body] = svc.github.created
    assert parse_marker(body) == (HEAD, True)
    [done] = [r for r in records if r.getMessage() == "review job finished"]
    assert done.outcome == "fatal" and done.levelno == logging.ERROR
    assert done.job_id in body  # the reference in the comment finds the log line


def test_a_failed_commit_is_retried_on_redelivery(service) -> None:
    github = FakeGitHub(comments=[comment(80, our_marker(HEAD, failed=True))])
    svc = service(github=github)
    svc.send("reopened", HEAD)
    svc.idle()
    [(comment_id, body)] = github.updated
    assert comment_id == 80 and parse_marker(body) == (HEAD, False)


def test_an_already_reviewed_commit_costs_nothing(service) -> None:
    svc = service(github=FakeGitHub(comments=[comment(81, our_marker(HEAD))]))
    svc.send("reopened", HEAD)
    svc.idle()
    assert svc.engine.calls == [] and svc.github.updated == [] and svc.github.created == []


def test_a_look_alike_comment_is_never_edited(service) -> None:
    github = FakeGitHub(comments=[comment(82, our_marker(NEWER), client_id=None)])
    svc = service(github=github)
    svc.send("opened", HEAD)
    svc.idle()
    assert github.updated == [] and len(github.created) == 1


def test_closed_pr_is_skipped(service) -> None:
    svc = service(github=FakeGitHub(pulls=[pull_at(HEAD, state="closed")]))
    svc.send("opened", HEAD)
    svc.idle()
    assert svc.engine.calls == [] and svc.github.created == []


def test_full_queue_answers_503(service) -> None:
    started, release = threading.Event(), threading.Event()

    def hold() -> None:
        started.set()
        assert release.wait(WAIT)

    svc = service(engine=FakeEngine(during=hold), workers=1, queue_size=1)
    svc.github.status[f"/pulls/{NUMBER + 1}"] = 404  # the waiting PR: skipped once it runs
    svc.send("opened", HEAD)
    assert started.wait(WAIT)
    other = event("opened", NEWER)
    other["pull_request"]["number"] = other["number"] = NUMBER + 1
    body, headers = svc._signed(other, delivery_id="other-pr")
    assert svc.client.post(URL, content=body, headers=headers).status_code == 202  # waits
    third = copy.deepcopy(other)
    third["pull_request"]["number"] = third["number"] = NUMBER + 2
    body, headers = svc._signed(third, delivery_id="third-pr")
    response = svc.client.post(URL, content=body, headers=headers)
    assert (response.status_code, response.json()["reason"]) == (503, "queue_full")
    release.set()
    svc.idle()
    assert len(svc.github.created) == 1


# ---------------------------------------------------------------------------
# Logs (acceptance criterion 9)
# ---------------------------------------------------------------------------


def test_logs_hold_no_secret_token_key_or_pr_text(service, records, rsa_pem: bytes) -> None:
    svc = service(github=FakeGitHub(comments=[comment(83, our_marker(NEWER))]))
    svc.send("opened", HEAD)
    svc.idle()
    assert any(r.getMessage() == "review job finished" for r in records)
    pem_line = rsa_pem.decode().splitlines()[1]
    forbidden = [TEST_SECRET, TOKEN, pem_line, PULL["title"], PATCH_TEXT, "Fake reasoning."]
    for record in records:
        text = record.getMessage() + " " + " ".join(str(v) for v in vars(record).values())
        for value in forbidden:
            assert value not in text, f"{value[:12]!r} leaked into {record.getMessage()!r}"


# ---------------------------------------------------------------------------
# Startup and shutdown (acceptance criterion 8)
# ---------------------------------------------------------------------------


@pytest.fixture
def full_env(tmp_path, rsa_pem: bytes) -> dict[str, str]:
    key = tmp_path / "app.pem"
    key.write_bytes(rsa_pem)
    return {
        "AVIVOPS_WEBHOOK_SECRET": TEST_SECRET,
        "AVIVOPS_ALLOWED_ACCOUNT_IDS": "101",
        "AVIVOPS_GITHUB_APP_CLIENT_ID": TEST_CLIENT_ID,
        "AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH": str(key),
        "ANTHROPIC_API_KEY": "sk-ant-test-never-used",
    }


def test_startup_from_the_environment_builds_the_real_pipeline(full_env, records) -> None:
    app = create_app(env=full_env)  # the real graph is built; nothing calls it
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert isinstance(app.state.queue, WorkerQueue)
        workers = [t for t in threading.enumerate() if t.name.startswith("avivops-worker-")]
        assert len(workers) == 2
    assert not any(t.is_alive() for t in workers)  # drained and stopped on shutdown
    assert not any("JEV_API_KEY" in r.getMessage() for r in records)
    assert all("sk-ant-test" not in r.getMessage() for r in records)


@pytest.mark.parametrize(
    "missing",
    [
        "AVIVOPS_GITHUB_APP_CLIENT_ID",
        "AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH",
        "ANTHROPIC_API_KEY",
    ],
)
def test_startup_fails_fast_without_a_required_setting(full_env, missing: str) -> None:
    full_env[missing] = "  "
    with pytest.raises(SettingsError, match=missing), TestClient(create_app(env=full_env)):
        pass


def test_anthropic_key_from_a_file_reaches_the_sdk_environment(full_env, tmp_path, monkeypatch) -> None:
    """M6.1: in GKE the key is a mounted file; startup puts it where the Anthropic SDK reads it.
    `setenv` first so monkeypatch restores the process environment afterwards."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder")
    key_file = tmp_path / "anthropic-api-key"
    key_file.write_text("sk-ant-from-file-never-used\n")
    del full_env["ANTHROPIC_API_KEY"]
    full_env["ANTHROPIC_API_KEY_FILE"] = str(key_file)
    with TestClient(create_app(env=full_env)) as client:
        assert client.get("/healthz").status_code == 200
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-from-file-never-used"


def test_webhook_secret_from_a_file_verifies_signatures(full_env, tmp_path, signed: SignedRequest) -> None:
    secret_file = tmp_path / "webhook-secret"
    secret_file.write_text(TEST_SECRET + "\n")  # the trailing newline is stripped
    del full_env["AVIVOPS_WEBHOOK_SECRET"]
    full_env["AVIVOPS_WEBHOOK_SECRET_FILE"] = str(secret_file)
    body, headers = signed({"zen": "m6.1"}, event="ping", delivery_id="m6-1-file-secret")
    with TestClient(create_app(env=full_env)) as client:
        assert client.post("/webhooks/github", content=b"{}").status_code == 401
        assert client.post("/webhooks/github", content=body, headers=headers).status_code != 401


def test_anthropic_key_and_file_together_fail(full_env, tmp_path) -> None:
    key_file = tmp_path / "anthropic-api-key"
    key_file.write_text("sk-ant-from-file-never-used")
    full_env["ANTHROPIC_API_KEY_FILE"] = str(key_file)
    with (
        pytest.raises(SettingsError, match="only one of ANTHROPIC_API_KEY and ANTHROPIC_API_KEY_FILE") as info,
        TestClient(create_app(env=full_env)),
    ):
        pass
    assert "sk-ant" not in str(info.value)


def test_startup_fails_on_a_wrong_key_file(full_env, tmp_path) -> None:
    (tmp_path / "not-a-key.pem").write_text("hello")
    full_env["AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH"] = str(tmp_path / "not-a-key.pem")
    with (
        pytest.raises(SettingsError, match="AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH") as info,
        TestClient(create_app(env=full_env)),
    ):
        pass
    assert "hello" not in str(info.value)


def test_jev_key_earns_a_warning(full_env, records) -> None:
    full_env["JEV_API_KEY"] = "jev-test-key"
    with TestClient(create_app(env=full_env)):
        pass
    warnings = [r for r in records if r.levelno == logging.WARNING and "JEV_API_KEY" in r.getMessage()]
    assert len(warnings) == 1
    assert all("jev-test-key" not in r.getMessage() for r in records)
