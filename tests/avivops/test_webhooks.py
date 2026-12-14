"""AvivOps M2.2: webhook size limit, signature and request checks. Offline."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator

import pytest
from conftest import TEST_SECRET, SignedRequest, signature, webhook_headers
from fastapi.testclient import TestClient

from avivops.app import create_app
from avivops.queue import RecordingJobQueue
from avivops.settings import Settings
from avivops.webhooks import WebhookRejected, verify_signature

URL = "/webhooks/github"
LIMIT = 4_096
PAYLOAD = {"action": "opened", "zen": "Keep it logically awesome."}


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = Settings(
        webhook_secret=TEST_SECRET, allowed_account_ids=frozenset({101}), max_body_bytes=LIMIT
    )
    with TestClient(create_app(settings, RecordingJobQueue())) as test_client:
        yield test_client


def _post(client: TestClient, body: bytes, headers: dict[str, str]):
    return client.post(URL, content=body, headers=headers)


# --- signature (unit) ---------------------------------------------------------------------


def test_verify_signature_accepts_valid_and_uppercase_hex() -> None:
    body = b'{"a": 1}'
    header = signature(body)
    verify_signature(TEST_SECRET.encode(), body, header)
    verify_signature(TEST_SECRET.encode(), body, "sha256=" + header[7:].upper())


@pytest.mark.parametrize(
    ("header", "reason"),
    [
        (None, "missing_signature"),
        ("", "missing_signature"),
        ("sha1=" + "a" * 40, "malformed_signature"),
        ("sha256=" + "z" * 64, "malformed_signature"),
        ("sha256=" + "a" * 63, "malformed_signature"),
        ("a" * 64, "malformed_signature"),
        ("sha256=" + "a" * 64, "bad_signature"),
    ],
)
def test_verify_signature_rejects(header: str | None, reason: str) -> None:
    with pytest.raises(WebhookRejected) as info:
        verify_signature(TEST_SECRET.encode(), b"{}", header)
    assert (info.value.status_code, info.value.reason) == (401, reason)


# --- through the app ----------------------------------------------------------------------


def test_valid_signed_request_passes_the_checks(
    client: TestClient, signed: SignedRequest
) -> None:
    # A `ping` passes every check and is only logged (M2.3); see test_filter.py for the rest.
    response = _post(client, *signed(PAYLOAD, event="ping"))
    assert (response.status_code, response.json()) == (200, {"status": "logged"})


def test_signed_with_another_secret_is_401(client: TestClient) -> None:
    body = json.dumps(PAYLOAD).encode()
    response = _post(client, body, webhook_headers(body, secret="another-secret-0123456789"))
    assert response.status_code == 401
    assert response.json() == {"status": "rejected", "reason": "bad_signature"}


def test_body_changed_after_signing_is_401(client: TestClient, signed: SignedRequest) -> None:
    body, headers = signed(PAYLOAD)
    response = _post(client, body.replace(b"opened", b"closed"), headers)
    assert response.status_code == 401


def test_missing_signature_is_401(client: TestClient, signed: SignedRequest) -> None:
    body, headers = signed(PAYLOAD)
    del headers["X-Hub-Signature-256"]
    response = _post(client, body, headers)
    assert (response.status_code, response.json()["reason"]) == (401, "missing_signature")


def test_sha1_header_alone_is_not_accepted(client: TestClient, signed: SignedRequest) -> None:
    body, headers = signed(PAYLOAD)
    headers["X-Hub-Signature"] = "sha1=" + "a" * 40
    del headers["X-Hub-Signature-256"]
    assert _post(client, body, headers).status_code == 401


def test_unsigned_invalid_json_is_401_not_400(client: TestClient) -> None:
    body = b"{not json"
    headers = webhook_headers(body)
    del headers["X-Hub-Signature-256"]
    assert _post(client, body, headers).status_code == 401


def test_signature_checked_before_headers(client: TestClient) -> None:
    body = b"{}"
    response = _post(client, body, {"X-Hub-Signature-256": "sha256=" + "0" * 64})
    assert response.status_code == 401


# --- size limit ---------------------------------------------------------------------------


def _big_payload() -> dict[str, str]:
    return {"zen": "x" * (LIMIT + 1)}


def test_body_over_limit_with_content_length_is_413(
    client: TestClient, signed: SignedRequest
) -> None:
    response = _post(client, *signed(_big_payload()))
    assert (response.status_code, response.json()["reason"]) == (413, "body_too_large")


def test_body_over_limit_without_content_length_is_413(
    client: TestClient, signed: SignedRequest
) -> None:
    body, headers = signed(_big_payload())

    def chunks() -> Iterator[bytes]:
        for start in range(0, len(body), 1_000):
            yield body[start : start + 1_000]

    response = client.post(URL, content=chunks(), headers=headers)
    assert response.status_code == 413


def test_body_over_limit_with_false_content_length_is_413(
    client: TestClient, signed: SignedRequest
) -> None:
    body, headers = signed(_big_payload())
    headers["Content-Length"] = "10"
    response = client.post(URL, content=body, headers=headers)
    assert response.status_code == 413


def test_body_at_limit_is_accepted(client: TestClient) -> None:
    filler = LIMIT - len(json.dumps({"zen": ""}).encode())
    body = json.dumps({"zen": "x" * filler}).encode()
    assert len(body) == LIMIT
    assert _post(client, body, webhook_headers(body, event="ping")).status_code == 200


# --- headers and JSON (after a valid signature) -------------------------------------------


@pytest.mark.parametrize(
    ("header", "reason"),
    [("X-GitHub-Event", "missing_event_header"), ("X-GitHub-Delivery", "missing_delivery_header")],
)
def test_missing_github_header_is_400(
    client: TestClient, signed: SignedRequest, header: str, reason: str
) -> None:
    body, headers = signed(PAYLOAD)
    del headers[header]
    response = _post(client, body, headers)
    assert (response.status_code, response.json()["reason"]) == (400, reason)


def test_odd_event_header_is_400(client: TestClient, signed: SignedRequest) -> None:
    body, headers = signed(PAYLOAD, event="pull request\n")
    assert _post(client, body, headers).status_code == 400


@pytest.mark.parametrize("body", [b"{not json", b"[1, 2]", b'"text"', b"\xff\xfe"])
def test_invalid_or_non_object_json_is_400(client: TestClient, body: bytes) -> None:
    response = _post(client, body, webhook_headers(body))
    assert (response.status_code, response.json()["reason"]) == (400, "invalid_json")


# --- logs ---------------------------------------------------------------------------------


def test_rejected_request_logs_no_signature_or_body(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    body = json.dumps({"secret_text": "PR BODY CONTENT"}).encode()
    headers = webhook_headers(body, secret="another-secret-0123456789", delivery_id="d-42")
    logger = logging.getLogger("avivops")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.DEBUG, logger="avivops"):
            assert _post(client, body, headers).status_code == 401
    finally:
        logger.removeHandler(caplog.handler)

    rejected = [r for r in caplog.records if r.getMessage() == "webhook rejected"]
    assert len(rejected) == 1
    assert (rejected[0].delivery_id, rejected[0].reason) == ("d-42", "bad_signature")
    dumped = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for forbidden in ("PR BODY CONTENT", headers["X-Hub-Signature-256"][7:], TEST_SECRET):
        assert forbidden not in dumped
