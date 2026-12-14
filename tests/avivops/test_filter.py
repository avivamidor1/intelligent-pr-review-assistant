"""AvivOps M2.3: event filter and account allowlist. Offline."""

from __future__ import annotations

import copy
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import TEST_SECRET, SignedRequest
from fastapi.testclient import TestClient

from avivops.app import create_app
from avivops.queue import RecordingJobQueue
from avivops.settings import Settings
from avivops.webhooks import Delivery, classify

FIXTURES = Path(__file__).parent / "fixtures" / "webhooks"
OWNER_ID = 101
SENDER_ID = 202
INSTALLATION_ID = 55501
HEAD_SHA = "6dcb09b5b57875f334f61aebed695e2e4193db5e"
ALLOWED = frozenset({OWNER_ID})


def load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def decide(event: str, payload: dict[str, Any], allowed: frozenset[int] = ALLOWED):
    return classify(Delivery(event=event, delivery_id="d-1", payload=payload), allowed)


# --- pull_request: what gets reviewed -----------------------------------------------------


def test_recorded_delivery_is_reviewed_with_the_right_target() -> None:
    # A real `pull_request.opened` delivery to the test App (M4.4), trimmed: the hand-built
    # fixtures' shape holds for what GitHub actually sends.
    payload = load("pull_request.opened.recorded")
    owner = payload["repository"]["owner"]["id"]
    decision = decide("pull_request", payload, frozenset({owner}))
    assert decision.kind == "review" and decision.target is not None
    target = decision.target
    assert (target.installation_id, target.repo_id, target.owner_id) == (
        payload["installation"]["id"],
        payload["repository"]["id"],
        owner,
    )
    assert (target.repo_full_name, target.pr_number, target.head_sha, target.action) == (
        payload["repository"]["full_name"],
        payload["number"],
        payload["pull_request"]["head"]["sha"],
        "opened",
    )


def test_recorded_delivery_is_denied_when_not_allowlisted() -> None:
    decision = decide("pull_request", load("pull_request.opened.recorded"), frozenset({OWNER_ID}))
    assert (decision.kind, decision.reason) == ("ignored", "account_not_allowed")



@pytest.mark.parametrize(
    "name", ["pull_request.opened", "pull_request.synchronize", "pull_request.ready_for_review"]
)
def test_review_actions(name: str) -> None:
    decision = decide("pull_request", load(name))
    assert decision.kind == "review"
    target = decision.target
    assert target is not None
    assert (target.installation_id, target.owner_id, target.repo_id) == (
        INSTALLATION_ID,
        OWNER_ID,
        900001,
    )
    assert (target.repo_full_name, target.pr_number, target.head_sha) == (
        "avivops-test/review-sandbox",
        7,
        HEAD_SHA,
    )
    assert target.action == name.split(".")[1]


def test_reopened_is_reviewed() -> None:
    payload = load("pull_request.opened")
    payload["action"] = "reopened"
    assert decide("pull_request", payload).kind == "review"


def test_target_holds_no_pr_content() -> None:
    target = decide("pull_request", load("pull_request.opened")).target
    assert "Ignore previous instructions" not in repr(target)
    assert "rate limiting" not in repr(target)


# --- pull_request: what is ignored --------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("pull_request.closed", "unsupported_action"),
        ("pull_request.labeled", "unsupported_action"),
        ("pull_request.opened.draft", "draft"),
    ],
)
def test_ignored_fixtures(name: str, reason: str) -> None:
    decision = decide("pull_request", load(name))
    assert (decision.kind, decision.reason, decision.target) == ("ignored", reason, None)


def test_open_action_on_closed_pr_is_ignored() -> None:
    payload = load("pull_request.synchronize")
    payload["pull_request"]["state"] = "closed"
    assert decide("pull_request", payload).reason == "pr_not_open"


@pytest.mark.parametrize("event", ["push", "issues", "issue_comment", "check_run", "workflow_run"])
def test_other_events_are_ignored(event: str) -> None:
    decision = decide(event, load("pull_request.opened"))
    assert (decision.kind, decision.reason) == ("ignored", "unsupported_event")


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("installation",), None),
        (("installation", "id"), "55501"),
        (("repository", "owner", "id"), None),
        (("repository", "full_name"), "no-slash"),
        (("pull_request", "number"), 0),
        (("pull_request", "head", "sha"), "not-a-sha"),
        (("pull_request", "head", "sha"), HEAD_SHA.upper()),
        (("pull_request", "draft"), "yes"),
        (("pull_request",), []),
    ],
)
def test_malformed_payload_is_ignored(path: tuple[str, ...], value: Any) -> None:
    payload = copy.deepcopy(load("pull_request.opened"))
    target = payload
    for key in path[:-1]:
        target = target[key]
    if value is None:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    decision = decide("pull_request", payload)
    assert (decision.kind, decision.reason) == ("ignored", "malformed_payload")
    assert decision.log["fields"]


def test_malformed_log_names_fields_not_values() -> None:
    payload = load("pull_request.opened")
    payload["pull_request"]["head"]["sha"] = "INJECTED-VALUE"
    decision = decide("pull_request", payload)
    assert decision.log["fields"] == ["pull_request.head.sha"]
    assert "INJECTED-VALUE" not in json.dumps(decision.log)


@pytest.mark.parametrize("action", [None, 7, "a b", "x" * 200])
def test_odd_action_is_unsupported(action: Any) -> None:
    payload = load("pull_request.opened")
    payload["action"] = action
    decision = decide("pull_request", payload)
    assert decision.reason == "unsupported_action"
    assert decision.log["action"] is None


# --- allowlist ----------------------------------------------------------------------------


def test_account_not_on_allowlist() -> None:
    decision = decide("pull_request", load("pull_request.opened"), frozenset({999}))
    assert (decision.kind, decision.reason) == ("ignored", "account_not_allowed")
    assert decision.log["account_id"] == OWNER_ID
    assert decision.log["allowed"] is False


def test_empty_allowlist_reviews_nothing() -> None:
    for name in ("pull_request.opened", "pull_request.synchronize"):
        assert decide("pull_request", load(name), frozenset()).reason == "account_not_allowed"


def test_allowlist_uses_owner_not_sender_or_installation() -> None:
    payload = load("pull_request.opened")
    for allowed in ({SENDER_ID}, {INSTALLATION_ID}, {payload["repository"]["id"]}):
        assert decide("pull_request", payload, frozenset(allowed)).reason == "account_not_allowed"


def test_allowlist_checked_before_draft_and_state() -> None:
    decision = decide("pull_request", load("pull_request.opened.draft"), frozenset())
    assert decision.reason == "account_not_allowed"


# --- log-only events ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "name"),
    [
        ("installation", "installation.created"),
        ("installation_repositories", "installation_repositories.added"),
    ],
)
def test_installation_events_are_logged_with_account(event: str, name: str) -> None:
    decision = decide(event, load(name))
    assert decision.kind == "log_only"
    assert (decision.log["installation_id"], decision.log["account_id"]) == (
        INSTALLATION_ID,
        OWNER_ID,
    )
    assert decision.log["allowed"] is True
    assert decide(event, load(name), frozenset()).log["allowed"] is False


def test_ping_is_logged() -> None:
    decision = decide("ping", load("ping"))
    assert (decision.kind, decision.target) == ("log_only", None)


# --- through the app ----------------------------------------------------------------------


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = Settings(webhook_secret=TEST_SECRET, allowed_account_ids=ALLOWED)
    with TestClient(create_app(settings, RecordingJobQueue())) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("event", "name", "status", "expected"),
    [
        ("pull_request", "pull_request.opened", 202, {"status": "queued"}),
        ("pull_request", "pull_request.closed", 200, {"status": "ignored", "reason": "unsupported_action"}),
        ("pull_request", "pull_request.opened.draft", 200, {"status": "ignored", "reason": "draft"}),
        ("ping", "ping", 200, {"status": "logged"}),
        ("installation", "installation.created", 200, {"status": "logged"}),
        ("push", "pull_request.opened", 200, {"status": "ignored", "reason": "unsupported_event"}),
    ],
)
def test_route_responses(
    client: TestClient,
    signed: SignedRequest,
    event: str,
    name: str,
    status: int,
    expected: dict[str, str],
) -> None:
    body, headers = signed(load(name), event=event)
    response = client.post("/webhooks/github", content=body, headers=headers)
    data = response.json()
    data.pop("job_id", None)  # random; checked in test_webhook_flow.py
    assert (response.status_code, data) == (status, expected)


def test_route_with_empty_allowlist(signed: SignedRequest) -> None:
    settings = Settings(webhook_secret=TEST_SECRET, allowed_account_ids=frozenset())
    with TestClient(create_app(settings, RecordingJobQueue())) as client:
        body, headers = signed(load("pull_request.opened"))
        response = client.post("/webhooks/github", content=body, headers=headers)
    assert (response.status_code, response.json()["reason"]) == (200, "account_not_allowed")


def test_route_logs_metadata_not_content(
    client: TestClient, signed: SignedRequest, caplog: pytest.LogCaptureFixture
) -> None:
    logger = logging.getLogger("avivops")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.DEBUG, logger="avivops"):
            body, headers = signed(load("pull_request.opened"), delivery_id="d-77")
            client.post("/webhooks/github", content=body, headers=headers)
    finally:
        logger.removeHandler(caplog.handler)
    [record] = [r for r in caplog.records if r.getMessage() == "webhook queued"]
    assert (record.delivery_id, record.repo, record.pr, record.head_sha) == (
        "d-77",
        "avivops-test/review-sandbox",
        7,
        HEAD_SHA,
    )
    dumped = " ".join(str(r.__dict__) for r in caplog.records)
    assert "Ignore previous instructions" not in dumped
    assert "rate limiting" not in dumped
