"""AvivOps M2.4: delivery dedupe and the recording job queue. Offline."""

from __future__ import annotations

import threading

import pytest

from avivops.queue import DeliveryDedupe, QueueFull, RecordingJobQueue, ReviewJob
from avivops.webhooks import ReviewTarget

TARGET = ReviewTarget(
    installation_id=55501,
    repo_id=900001,
    repo_full_name="avivops-test/review-sandbox",
    owner_id=101,
    pr_number=7,
    head_sha="6dcb09b5b57875f334f61aebed695e2e4193db5e",
    action="opened",
)


def test_claim_once() -> None:
    dedupe = DeliveryDedupe(10)
    assert dedupe.claim("a") is True
    assert dedupe.claim("a") is False
    assert dedupe.claim("b") is True
    assert len(dedupe) == 2


def test_oldest_forgotten_first() -> None:
    dedupe = DeliveryDedupe(2)
    assert dedupe.claim("a") and dedupe.claim("b")
    assert dedupe.claim("c")  # forgets "a"
    assert len(dedupe) == 2
    assert dedupe.claim("a") is True  # "a" is new again; this forgets "b"
    assert dedupe.claim("c") is False


def test_seen_again_counts_as_recent() -> None:
    dedupe = DeliveryDedupe(2)
    dedupe.claim("a")
    dedupe.claim("b")
    assert dedupe.claim("a") is False  # "a" is now the most recent
    dedupe.claim("c")  # forgets "b", not "a"
    assert dedupe.claim("a") is False
    assert dedupe.claim("b") is True


def test_release_allows_a_new_claim() -> None:
    dedupe = DeliveryDedupe(10)
    dedupe.claim("a")
    dedupe.release("a")
    assert dedupe.claim("a") is True
    dedupe.release("never-claimed")  # no error


def test_concurrent_claims_have_one_winner() -> None:
    dedupe = DeliveryDedupe(100)
    results: list[bool] = []
    barrier = threading.Barrier(50)

    def claim() -> None:
        barrier.wait()
        results.append(dedupe.claim("same-id"))

    threads = [threading.Thread(target=claim) for _ in range(50)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(True) == 1
    assert results.count(False) == 49


@pytest.mark.parametrize("size", [0, -1])
def test_sizes_must_be_positive(size: int) -> None:
    with pytest.raises(ValueError):
        DeliveryDedupe(size)
    with pytest.raises(ValueError):
        RecordingJobQueue(size)


def test_job_from_target() -> None:
    job = ReviewJob.create("d-1", TARGET)
    assert len(job.job_id) == 32
    assert job.delivery_id == "d-1"
    assert job.received_at.tzinfo is not None
    assert (job.installation_id, job.repo_full_name, job.pr_number, job.head_sha) == (
        55501,
        "avivops-test/review-sandbox",
        7,
        TARGET.head_sha,
    )
    assert ReviewJob.create("d-1", TARGET).job_id != job.job_id


def test_recording_queue_is_bounded() -> None:
    queue = RecordingJobQueue(max_size=2)
    queue.submit(ReviewJob.create("d-1", TARGET))
    queue.submit(ReviewJob.create("d-2", TARGET))
    with pytest.raises(QueueFull):
        queue.submit(ReviewJob.create("d-3", TARGET))
    assert [job.delivery_id for job in queue.jobs] == ["d-1", "d-2"]
