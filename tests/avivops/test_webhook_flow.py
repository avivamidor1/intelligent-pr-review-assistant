"""AvivOps M2.4: the whole webhook flow through the app (M2 acceptance criteria). Offline."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import TEST_SECRET, SignedRequest, webhook_headers
from fastapi.testclient import TestClient

from avivops.app import create_app
from avivops.queue import QueueFull, RecordingJobQueue, ReviewJob
from avivops.settings import Settings

FIXTURES = Path(__file__).parent / "fixtures" / "webhooks"
URL = "/webhooks/github"
HEAD_SHA = "6dcb09b5b57875f334f61aebed695e2e4193db5e"


def load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def _settings(ids: frozenset[int] = frozenset({101})) -> Settings:
    return Settings(webhook_secret=TEST_SECRET, allowed_account_ids=ids)


@pytest.fixture
def queue() -> RecordingJobQueue:
    return RecordingJobQueue()


@pytest.fixture
def client(queue: RecordingJobQueue) -> Iterator[TestClient]:
    with TestClient(create_app(_settings(), queue)) as test_client:
        yield test_client


def _send(client: TestClient, signed: SignedRequest, name: str, **options: str):
    body, headers = signed(load(name), **options)
    return client.post(URL, content=body, headers=headers)


def test_valid_opened_is_queued_once(
    client: TestClient, queue: RecordingJobQueue, signed: SignedRequest
) -> None:
    response = _send(client, signed, "pull_request.opened", delivery_id="d-1")
    assert response.status_code == 202
    [job] = queue.jobs
    assert response.json() == {"status": "queued", "job_id": job.job_id}
    assert (job.delivery_id, job.installation_id, job.owner_id, job.repo_id) == (
        "d-1",
        55501,
        101,
        900001,
    )
    assert (job.repo_full_name, job.pr_number, job.head_sha, job.action) == (
        "avivops-test/review-sandbox",
        7,
        HEAD_SHA,
        "opened",
    )


def test_duplicate_delivery_is_not_requeued(
    client: TestClient, queue: RecordingJobQueue, signed: SignedRequest
) -> None:
    assert _send(client, signed, "pull_request.opened", delivery_id="d-1").status_code == 202
    response = _send(client, signed, "pull_request.opened", delivery_id="d-1")
    assert (response.status_code, response.json()) == (200, {"status": "duplicate"})
    assert len(queue.jobs) == 1


def test_duplicate_of_an_ignored_delivery(
    client: TestClient, queue: RecordingJobQueue, signed: SignedRequest
) -> None:
    assert _send(client, signed, "ping", event="ping", delivery_id="d-p").status_code == 200
    response = _send(client, signed, "ping", event="ping", delivery_id="d-p")
    assert response.json() == {"status": "duplicate"}
    assert queue.jobs == []


def test_new_delivery_for_same_pr_is_a_new_job(
    client: TestClient, queue: RecordingJobQueue, signed: SignedRequest
) -> None:
    _send(client, signed, "pull_request.opened", delivery_id="d-1")
    _send(client, signed, "pull_request.synchronize", delivery_id="d-2")
    assert [job.action for job in queue.jobs] == ["opened", "synchronize"]


def test_rejected_signature_does_not_claim_the_id(
    client: TestClient, queue: RecordingJobQueue, signed: SignedRequest
) -> None:
    body, headers = signed(load("pull_request.opened"), delivery_id="d-1")
    bad = webhook_headers(body, secret="another-secret-0123456789", delivery_id="d-1")
    assert client.post(URL, content=body, headers=bad).status_code == 401
    assert client.post(URL, content=body, headers=headers).status_code == 202
    assert len(queue.jobs) == 1


class _FullOnce(RecordingJobQueue):
    """Refuses the first job, then accepts: a queue that frees up between deliveries."""

    def __init__(self) -> None:
        super().__init__()
        self.refuse = True

    def submit(self, job: ReviewJob) -> None:
        if self.refuse:
            self.refuse = False
            raise QueueFull
        super().submit(job)


def test_queue_full_is_503_and_redelivery_works(signed: SignedRequest) -> None:
    queue = _FullOnce()
    with TestClient(create_app(_settings(), queue)) as client:
        first = _send(client, signed, "pull_request.opened", delivery_id="d-1")
        assert (first.status_code, first.json()) == (
            503,
            {"status": "rejected", "reason": "queue_full"},
        )
        assert queue.jobs == []
        again = _send(client, signed, "pull_request.opened", delivery_id="d-1")
        assert again.status_code == 202
        assert len(queue.jobs) == 1


@pytest.mark.parametrize(
    ("name", "event"),
    [
        ("pull_request.closed", "pull_request"),
        ("pull_request.labeled", "pull_request"),
        ("pull_request.opened.draft", "pull_request"),
        ("ping", "ping"),
        ("installation.created", "installation"),
        ("installation_repositories.added", "installation_repositories"),
        ("pull_request.opened", "push"),
    ],
)
def test_no_job_for_ignored_or_logged_events(
    client: TestClient, queue: RecordingJobQueue, signed: SignedRequest, name: str, event: str
) -> None:
    response = _send(client, signed, name, event=event)
    assert response.status_code == 200
    assert queue.jobs == []


def test_no_job_when_account_not_allowed(signed: SignedRequest) -> None:
    for ids in (frozenset(), frozenset({999})):
        queue = RecordingJobQueue()
        with TestClient(create_app(_settings(ids), queue)) as client:
            response = _send(client, signed, "pull_request.opened")
        assert response.json() == {"status": "ignored", "reason": "account_not_allowed"}
        assert queue.jobs == []


def test_default_queue_is_the_recording_stub(signed: SignedRequest) -> None:
    app = create_app(_settings())
    with TestClient(app) as client:
        assert _send(client, signed, "pull_request.opened").status_code == 202
        assert isinstance(app.state.queue, RecordingJobQueue)
        assert len(app.state.queue.jobs) == 1


def test_logs_of_a_full_flow_hold_no_secret_or_content(
    client: TestClient, signed: SignedRequest, caplog: pytest.LogCaptureFixture
) -> None:
    body, headers = signed(load("pull_request.opened"), delivery_id="d-9")
    logger = logging.getLogger("avivops")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.DEBUG, logger="avivops"):
            client.post(URL, content=body, headers=headers)
            client.post(URL, content=body, headers=headers)  # duplicate
    finally:
        logger.removeHandler(caplog.handler)

    outcomes = [getattr(r, "outcome", None) for r in caplog.records]
    assert outcomes.count("queued") == 1 and outcomes.count("duplicate") == 1
    dumped = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for forbidden in (
        TEST_SECRET,
        headers["X-Hub-Signature-256"][7:],
        "Ignore previous instructions",
        "Add rate limiting",
    ):
        assert forbidden not in dumped
