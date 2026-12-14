"""AvivOps M4.1: the worker queue (bounded, coalescing, one job per PR, drain). Offline.

Threads are synchronised with events, never with sleeps. Every wait has a timeout, so a bug
fails the test instead of hanging it.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator

import pytest

from avivops.logging import error_fields
from avivops.queue import QueueFull, ReviewJob, Superseded, WorkerQueue
from avivops.webhooks import ReviewTarget

WAIT = 5.0  # seconds; only reached when something is broken
SHA_1 = "1" * 40
SHA_2 = "2" * 40


def make_job(pr: int = 7, sha: str = SHA_1, repo_id: int = 900001) -> ReviewJob:
    return ReviewJob.create(
        f"delivery-{pr}-{sha[:4]}",
        ReviewTarget(
            installation_id=55501,
            repo_id=repo_id,
            repo_full_name="avivops-test/review-sandbox",
            owner_id=101,
            pr_number=pr,
            head_sha=sha,
            action="synchronize",
        ),
    )


class Handler:
    """Records each job it runs. Jobs whose PR number is in `block` wait for `release(pr)`."""

    def __init__(self, block: set[int] | None = None, fail: set[int] | None = None) -> None:
        self.block = block or set()
        self.fail = fail or set()
        self.handled: list[ReviewJob] = []
        self.superseded_at_end: dict[str, bool] = {}
        self._started: dict[int, threading.Event] = {}
        self._release: dict[int, threading.Event] = {}
        self._lock = threading.Lock()

    def _event(self, table: dict[int, threading.Event], pr: int) -> threading.Event:
        with self._lock:
            return table.setdefault(pr, threading.Event())

    def __call__(self, job: ReviewJob, superseded: Superseded) -> None:
        self._event(self._started, job.pr_number).set()
        if job.pr_number in self.block:
            assert self._event(self._release, job.pr_number).wait(WAIT), "never released"
        with self._lock:
            self.handled.append(job)
            self.superseded_at_end[job.job_id] = superseded()
        if job.pr_number in self.fail:
            raise RuntimeError("secret diff text that must not be logged")

    def wait_started(self, pr: int) -> None:
        assert self._event(self._started, pr).wait(WAIT), f"PR {pr} never started"

    def release(self, pr: int) -> None:
        self._event(self._release, pr).set()

    def release_all(self) -> None:
        for pr in list(self.block):
            self.release(pr)


@pytest.fixture
def make_queue() -> Iterator:
    made: list[tuple[WorkerQueue, Handler]] = []

    def build(handler: Handler, *, workers: int = 1, max_waiting: int = 10, drain: float = WAIT):
        queue = WorkerQueue(handler, workers=workers, max_waiting=max_waiting, drain_timeout_s=drain)
        queue.start()
        made.append((queue, handler))
        return queue

    yield build
    for queue, handler in made:  # never leave blocked threads behind
        handler.release_all()
        queue.shutdown()


# ---------------------------------------------------------------------------
# Running jobs
# ---------------------------------------------------------------------------


def test_runs_a_submitted_job(make_queue) -> None:
    handler = Handler()
    queue = make_queue(handler)
    job = make_job()
    queue.submit(job)
    assert queue.wait_until_idle(WAIT)
    assert handler.handled == [job]
    assert handler.superseded_at_end[job.job_id] is False


def test_jobs_for_different_prs_run_in_order(make_queue) -> None:
    handler = Handler()
    queue = make_queue(handler)
    jobs = [make_job(pr=n) for n in (1, 2, 3)]
    for job in jobs:
        queue.submit(job)
    assert queue.wait_until_idle(WAIT)
    assert handler.handled == jobs


def test_several_workers_run_prs_in_parallel(make_queue) -> None:
    handler = Handler(block={1, 2})
    queue = make_queue(handler, workers=2)
    queue.submit(make_job(pr=1))
    queue.submit(make_job(pr=2))
    handler.wait_started(1)
    handler.wait_started(2)  # both started while neither has finished
    assert queue.running == 2
    handler.release_all()
    assert queue.wait_until_idle(WAIT)


def test_concurrent_submits_each_run_once(make_queue) -> None:
    handler = Handler()
    queue = make_queue(handler, workers=4, max_waiting=200)
    jobs = [make_job(pr=n) for n in range(1, 101)]
    threads = [threading.Thread(target=queue.submit, args=(job,)) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT)
    assert queue.wait_until_idle(WAIT)
    assert sorted(job.job_id for job in handler.handled) == sorted(job.job_id for job in jobs)


# ---------------------------------------------------------------------------
# Bound, coalescing, one job per PR
# ---------------------------------------------------------------------------


def test_full_queue_rejects_a_new_pr(make_queue) -> None:
    handler = Handler(block={1})
    queue = make_queue(handler, max_waiting=2)
    queue.submit(make_job(pr=1))
    handler.wait_started(1)  # running, not waiting
    queue.submit(make_job(pr=2))
    queue.submit(make_job(pr=3))
    with pytest.raises(QueueFull):
        queue.submit(make_job(pr=4))
    assert queue.waiting == 2


def test_a_waiting_pr_coalesces_even_when_full(make_queue) -> None:
    handler = Handler(block={1})
    queue = make_queue(handler, max_waiting=1)
    queue.submit(make_job(pr=1))
    handler.wait_started(1)
    queue.submit(make_job(pr=2, sha=SHA_1))
    queue.submit(make_job(pr=2, sha=SHA_2))  # replaces the waiting one: no QueueFull
    assert queue.waiting == 1


def test_coalescing_keeps_the_newest_job_in_the_old_place(make_queue, caplog) -> None:
    handler = Handler(block={1})
    queue = make_queue(handler)
    queue.submit(make_job(pr=1))
    handler.wait_started(1)
    old_b = make_job(pr=2, sha=SHA_1)
    c = make_job(pr=3)
    new_b = make_job(pr=2, sha=SHA_2)
    with caplog.at_level(logging.INFO, logger="avivops"):
        queue.submit(old_b)
        queue.submit(c)
        queue.submit(new_b)
    handler.release(1)
    assert queue.wait_until_idle(WAIT)
    assert [job.job_id for job in handler.handled[1:]] == [new_b.job_id, c.job_id]
    assert old_b not in handler.handled
    coalesced = [r for r in caplog.records if r.getMessage() == "job coalesced"]
    assert len(coalesced) == 1
    assert (coalesced[0].job_id, coalesced[0].replaced_job_id) == (new_b.job_id, old_b.job_id)


def test_one_job_per_pr_at_a_time(make_queue) -> None:
    handler = Handler(block={7})
    queue = make_queue(handler, workers=2)
    first = make_job(pr=7, sha=SHA_1)
    second = make_job(pr=7, sha=SHA_2)
    queue.submit(first)
    handler.wait_started(7)
    queue.submit(second)
    # A second worker is idle, but the PR is busy: the newer job waits.
    assert queue.wait_until_idle(0.05) is False
    assert (queue.running, queue.waiting) == (1, 1)
    assert handler.handled == []
    handler.release(7)
    assert queue.wait_until_idle(WAIT)
    assert [job.job_id for job in handler.handled] == [first.job_id, second.job_id]


def test_other_prs_overtake_a_pr_that_is_busy(make_queue) -> None:
    handler = Handler(block={7})
    queue = make_queue(handler, workers=2)
    queue.submit(make_job(pr=7, sha=SHA_1))
    handler.wait_started(7)
    queue.submit(make_job(pr=7, sha=SHA_2))  # must wait for PR 7
    other = make_job(pr=8)
    queue.submit(other)  # the idle worker takes it
    handler.wait_started(8)
    handler.release(7)
    assert queue.wait_until_idle(WAIT)
    assert handler.handled[0] is other


# ---------------------------------------------------------------------------
# Superseded
# ---------------------------------------------------------------------------


def test_a_newer_commit_supersedes_the_running_job(make_queue) -> None:
    handler = Handler(block={7})
    queue = make_queue(handler)
    first = make_job(pr=7, sha=SHA_1)
    queue.submit(first)
    handler.wait_started(7)
    second = make_job(pr=7, sha=SHA_2)
    queue.submit(second)
    handler.release(7)
    assert queue.wait_until_idle(WAIT)
    assert handler.superseded_at_end == {first.job_id: True, second.job_id: False}


def test_the_same_commit_again_does_not_supersede(make_queue) -> None:
    handler = Handler(block={7})
    queue = make_queue(handler)
    first = make_job(pr=7, sha=SHA_1)
    queue.submit(first)
    handler.wait_started(7)
    queue.submit(make_job(pr=7, sha=SHA_1))  # e.g. a manual redelivery
    handler.release(7)
    assert queue.wait_until_idle(WAIT)
    assert handler.superseded_at_end[first.job_id] is False


def test_another_pr_does_not_supersede(make_queue) -> None:
    handler = Handler(block={7})
    queue = make_queue(handler)
    first = make_job(pr=7)
    queue.submit(first)
    handler.wait_started(7)
    queue.submit(make_job(pr=8, sha=SHA_2))
    queue.submit(make_job(pr=7, sha=SHA_1, repo_id=900002))  # same number, other repository
    handler.release(7)
    assert queue.wait_until_idle(WAIT)
    assert handler.superseded_at_end[first.job_id] is False


# ---------------------------------------------------------------------------
# Failures
# ---------------------------------------------------------------------------


def test_a_crashing_job_does_not_kill_its_worker(make_queue, caplog) -> None:
    handler = Handler(fail={1})
    queue = make_queue(handler, workers=1)
    with caplog.at_level(logging.INFO, logger="avivops"):
        queue.submit(make_job(pr=1))
        queue.submit(make_job(pr=2))
        assert queue.wait_until_idle(WAIT)
    assert [job.pr_number for job in handler.handled] == [1, 2]
    crashed = [r for r in caplog.records if r.getMessage() == "job crashed"]
    assert len(crashed) == 1
    record = crashed[0]
    assert record.levelno == logging.ERROR
    assert record.error_type == "RuntimeError"
    assert any("in __call__" in frame for frame in record.stack)
    assert record.exc_info is None  # the formatter would print the message
    assert all("secret diff text" not in str(value) for value in vars(record).values())


def test_error_fields_never_include_the_message() -> None:
    try:
        raise ValueError("diff line: password = 'hunter2'")
    except ValueError as exc:
        fields = error_fields(exc)
    assert fields["error_type"] == "ValueError"
    assert fields["stack"] and all("test_worker_queue.py" in f for f in fields["stack"])
    assert "hunter2" not in str(fields)


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


def test_not_started_or_stopped_queue_rejects() -> None:
    queue = WorkerQueue(Handler(), workers=1, max_waiting=1, drain_timeout_s=0)
    with pytest.raises(QueueFull):
        queue.submit(make_job())
    queue.start()
    assert queue.shutdown() is True
    with pytest.raises(QueueFull):
        queue.submit(make_job())


def test_start_twice_is_an_error(make_queue) -> None:
    queue = make_queue(Handler())
    with pytest.raises(RuntimeError):
        queue.start()


def test_workers_are_named_daemon_threads(make_queue) -> None:
    make_queue(Handler(), workers=3)
    names = {t.name for t in threading.enumerate() if t.name.startswith("avivops-worker-")}
    assert {"avivops-worker-1", "avivops-worker-2", "avivops-worker-3"} <= names
    assert all(t.daemon for t in threading.enumerate() if t.name.startswith("avivops-worker-"))


def test_shutdown_drops_waiting_jobs_and_waits_for_running_ones(caplog) -> None:
    handler = Handler(block={1})
    queue = WorkerQueue(handler, workers=1, max_waiting=10, drain_timeout_s=WAIT)
    queue.start()
    running = make_job(pr=1)
    waiting = make_job(pr=2)
    queue.submit(running)
    handler.wait_started(1)
    queue.submit(waiting)

    result: list[bool] = []
    with caplog.at_level(logging.INFO, logger="avivops"):
        stopper = threading.Thread(target=lambda: result.append(queue.shutdown()))
        stopper.start()
        # Shutdown clears the waiting jobs and stops accepting in one locked step.
        tick = threading.Event()
        for _ in range(5000):
            if queue.waiting == 0:
                break
            tick.wait(0.001)
        assert queue.waiting == 0
        with pytest.raises(QueueFull):  # no longer accepting, while still draining
            queue.submit(make_job(pr=3))
        assert queue.running == 1
        handler.release(1)
        stopper.join(WAIT)

    assert result == [True]
    assert [job.job_id for job in handler.handled] == [running.job_id]  # pr 2 never ran
    dropped = [r for r in caplog.records if r.getMessage() == "job dropped at shutdown"]
    assert [r.job_id for r in dropped] == [waiting.job_id]


def test_drain_timeout_abandons_a_stuck_job(caplog) -> None:
    handler = Handler(block={1})
    queue = WorkerQueue(handler, workers=1, max_waiting=1, drain_timeout_s=0.05)
    queue.start()
    queue.submit(make_job(pr=1))
    handler.wait_started(1)
    try:
        with caplog.at_level(logging.INFO, logger="avivops"):
            assert queue.shutdown() is False
        timed_out = [r for r in caplog.records if r.getMessage().startswith("drain timed out")]
        assert len(timed_out) == 1 and timed_out[0].running == 1
    finally:
        handler.release(1)


@pytest.mark.parametrize(
    ("workers", "max_waiting", "drain"), [(0, 1, 0), (1, 0, 0), (1, 1, -1)]
)
def test_constructor_checks_its_limits(workers: int, max_waiting: int, drain: float) -> None:
    with pytest.raises(ValueError):
        WorkerQueue(Handler(), workers=workers, max_waiting=max_waiting, drain_timeout_s=drain)
