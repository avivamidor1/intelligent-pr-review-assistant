"""AvivOps M9.2: deploy/workload.sh reads, pauses and resumes the workload. Offline.

docs/avivops/phase-1/13-m9-plan.md decision 4. The script runs for real (bash) against a fake
`kubectl` and a fake `curl` on PATH that record every call and play back a given state: the
Deployment's replicas (unset = no Deployment), whether the Ingress exists, exit codes, and after
how many attempts the public endpoint answers 200. Nothing reaches a cluster or the network.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "workload.sh"
INGRESS = ROOT / "deploy" / "k8s" / "60-ingress.yaml"
IMAGE = "us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:0123456789ab"

FAKE_KUBECTL = r"""#!/usr/bin/env bash
echo "kubectl $*" >>"$FAKE_LOG"
case "$*" in
    *"get deployment avivops"*"{.spec.replicas}"*)
        printf '%s' "${FAKE_REPLICAS:-}" ;;
    *"get ingress avivops"*)
        if [ "${FAKE_INGRESS:-0}" = 1 ]; then printf 'ingress.networking.k8s.io/avivops'; fi ;;
    *"{.spec.template.spec.containers[0].image}"*)
        printf '%s' "$FAKE_IMAGE" ;;
    *" apply "*) exit "${FAKE_APPLY_RC:-0}" ;;
    *" delete "*) exit "${FAKE_DELETE_RC:-0}" ;;
    *" scale "*) exit "${FAKE_SCALE_RC:-0}" ;;
    *"rollout status"*) exit "${FAKE_ROLLOUT_RC:-0}" ;;
esac
"""

# Each endpoint answers from a space-separated sequence, one value per call; the last value
# repeats (FAKE_HEALTHZ_SEQ for /healthz, FAKE_WEBHOOK_SEQ for the unsigned POST).
FAKE_CURL = r"""#!/usr/bin/env bash
echo "curl $*" >>"$FAKE_LOG"
answer() {
    n=$(( $(cat "$FAKE_DIR/$1.count" 2>/dev/null || echo 0) + 1 ))
    echo "$n" >"$FAKE_DIR/$1.count"
    set -- $2
    [ "$n" -le $# ] || n=$#
    eval "printf '%s' \"\${$n}\""
}
case "$*" in
    *"-X POST"*) answer webhook "${FAKE_WEBHOOK_SEQ:-401}" ;;
    *"/healthz"*) answer healthz "${FAKE_HEALTHZ_SEQ:-200}" ;;
esac
"""


@dataclass
class Run:
    code: int
    calls: list[str]
    stdout: str
    stderr: str
    summary: str

    def kubectl(self, fragment: str) -> list[str]:
        return [c for c in self.calls if c.startswith("kubectl") and fragment in c]

    def changes(self) -> list[str]:
        return [c for c in self.calls if c.startswith("kubectl") and any(v in c for v in (" apply ", " delete ", " scale "))]

    @property
    def curls(self) -> list[str]:
        return [c for c in self.calls if c.startswith("curl")]

    @property
    def endpoints(self) -> list[str]:
        """'healthz' or 'webhook' per curl call, in order."""
        return ["webhook" if "-X POST" in c else "healthz" for c in self.curls]

    def count(self, endpoint: str) -> int:
        return self.endpoints.count(endpoint)


@pytest.fixture
def workload(tmp_path: Path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("kubectl", FAKE_KUBECTL), ("curl", FAKE_CURL)):
        path = bin_dir / name
        path.write_text(body)
        path.chmod(0o755)

    def run(*args: str, **state: str) -> Run:
        log = tmp_path / "calls.log"
        log.write_text("")
        for counter in ("healthz.count", "webhook.count"):
            (tmp_path / counter).unlink(missing_ok=True)
        summary = tmp_path / "summary.md"
        summary.write_text("")
        env = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "FAKE_LOG": str(log),
            "FAKE_DIR": str(tmp_path),
            "FAKE_IMAGE": IMAGE,
            "GITHUB_STEP_SUMMARY": str(summary),
            "AVIVOPS_HTTPS_ATTEMPTS": "8",
            "AVIVOPS_HTTPS_DELAY_S": "0",
            **state,
        }
        done = subprocess.run([str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=30)
        return Run(done.returncode, log.read_text().splitlines(), done.stdout, done.stderr, summary.read_text())

    return run


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ({"FAKE_REPLICAS": "0"}, "paused"),
        ({"FAKE_REPLICAS": "1", "FAKE_INGRESS": "1"}, "live"),
        ({"FAKE_REPLICAS": "0", "FAKE_INGRESS": "1"}, "break"),
        ({"FAKE_REPLICAS": "1"}, "break"),
        ({}, "absent"),
    ],
)
def test_status_prints_one_word_and_changes_nothing(workload, state: dict[str, str], expected: str) -> None:
    run = workload("status", **state)
    assert run.code == 0, run.stderr
    assert run.stdout == f"{expected}\n"
    assert run.changes() == [] and run.curls == []
    if expected != "absent":
        assert f"image={IMAGE}" in run.stderr
        assert run.summary == f"Workload: **{expected}**, image `{IMAGE}`\n"


# ---------------------------------------------------------------------------
# resume
# ---------------------------------------------------------------------------


def test_resume_applies_the_ingress_scales_to_one_and_waits_for_a_stable_endpoint(workload) -> None:
    run = workload("resume", FAKE_REPLICAS="0", FAKE_HEALTHZ_SEQ="502 502 200")
    assert run.code == 0, run.stderr
    assert run.changes() == [
        f"kubectl apply -f {INGRESS}",
        "kubectl -n avivops scale deployment avivops --replicas=1",
    ]
    assert run.kubectl("rollout status deployment avivops --timeout=5m")
    # Two 502s (no webhook tried), then three good rounds of /healthz + unsigned webhook.
    assert run.endpoints == ["healthz", "healthz", *["healthz", "webhook"] * 3]
    assert all("https://api.avivops.com/healthz" in c for c in run.curls if "/healthz" in c)
    assert run.curls[-1].endswith("-X POST https://api.avivops.com/webhooks/github")
    assert "live: /healthz 200 and unsigned webhook 401, 3 rounds in a row" in run.stderr
    assert "Resumed AvivOps (was **paused**)" in run.summary
    assert not run.kubectl(" delete ")


def test_the_default_wait_is_fifteen_minutes_and_three_stable_rounds() -> None:
    # The approval asked for at least ~10 minutes (a slow Ingress cold start); M9.7a added the
    # three rounds in a row.
    text = SCRIPT.read_text()
    assert "HTTPS_ATTEMPTS=${AVIVOPS_HTTPS_ATTEMPTS:-90}" in text
    assert "HTTPS_DELAY_S=${AVIVOPS_HTTPS_DELAY_S:-10}" in text
    assert "STABLE_ROUNDS=${AVIVOPS_STABLE_ROUNDS:-3}" in text
    assert "HTTPS_TIMEOUT_S=${AVIVOPS_HTTPS_TIMEOUT_S:-900}" in text


def test_the_wall_clock_limit_ends_the_wait(workload) -> None:
    # A round can outlast its sleep (curl timeouts), so the wait is also capped in seconds.
    run = workload("resume", FAKE_REPLICAS="0", AVIVOPS_HTTPS_TIMEOUT_S="0")
    assert run.code == 1
    assert run.count("healthz") == 1  # one good round, then the limit, before a stable streak
    assert "not stable after" in run.stderr


def test_the_first_ci_runs_404_after_a_200_doesnt_pass_the_check(workload) -> None:
    """M9.7: /healthz 200, then the unsigned POST hit the LB's default backend (404)."""
    run = workload("resume", FAKE_REPLICAS="0", FAKE_WEBHOOK_SEQ="404 401")
    assert run.code == 0, run.stderr
    assert run.count("webhook") == 4  # the 404 round, then three good ones
    assert "round 1: /healthz 200, unsigned webhook 404; not stable yet, counting again" in run.stderr


def test_a_failure_mid_streak_starts_the_count_over(workload) -> None:
    run = workload("resume", FAKE_REPLICAS="0", FAKE_HEALTHZ_SEQ="200 200 502 200 200 200")
    assert run.code == 0, run.stderr
    assert run.count("healthz") == 6 and run.count("webhook") == 5
    assert "round 3: /healthz 502, unsigned webhook not tried; not stable yet" in run.stderr


def test_resume_fails_when_https_never_answers(workload) -> None:
    run = workload("resume", FAKE_REPLICAS="0", FAKE_HEALTHZ_SEQ="502")
    assert run.code == 1
    assert run.count("healthz") == 8 and run.count("webhook") == 0
    assert "not stable after" in run.stderr and "last /healthz 502, unsigned webhook not tried" in run.stderr
    assert not run.kubectl(" delete ")  # restoring the state is the caller's job (e2e.yml's restore)


def test_resume_fails_when_an_unsigned_webhook_isnt_rejected(workload) -> None:
    run = workload("resume", FAKE_REPLICAS="0", FAKE_WEBHOOK_SEQ="202")
    assert run.code == 1
    assert run.count("webhook") == 8
    assert "last /healthz 200, unsigned webhook 202" in run.stderr


def test_an_endpoint_that_never_settles_fails(workload) -> None:
    run = workload("resume", FAKE_REPLICAS="0", FAKE_WEBHOOK_SEQ="401 401 404 401 401 404 401 401 404")
    assert run.code == 1
    assert "not stable after" in run.stderr


def test_the_number_of_rounds_can_be_set(workload) -> None:
    run = workload("resume", FAKE_REPLICAS="0", AVIVOPS_STABLE_ROUNDS="1", FAKE_WEBHOOK_SEQ="404 401")
    assert run.code == 0, run.stderr
    assert run.count("webhook") == 2


def test_resume_fails_on_a_failed_rollout_before_any_curl(workload) -> None:
    run = workload("resume", FAKE_REPLICAS="0", FAKE_ROLLOUT_RC="1")
    assert run.code != 0
    assert run.curls == []


def test_resume_refuses_without_a_deployment(workload) -> None:
    run = workload("resume")
    assert run.code == 1
    assert "deploy with deploy/deploy.sh first" in run.stderr
    assert run.changes() == []


def test_resume_dry_run_is_server_side_only(workload) -> None:
    run = workload("resume", "--dry-run", FAKE_REPLICAS="0")
    assert run.code == 0, run.stderr
    assert run.changes() == [
        f"kubectl apply --dry-run=server -f {INGRESS}",
        "kubectl -n avivops scale deployment avivops --replicas=1 --dry-run=server",
    ]
    assert not run.kubectl("rollout status") and run.curls == []
    assert run.summary == ""


def test_resume_when_live_is_harmless(workload) -> None:
    run = workload("resume", FAKE_REPLICAS="1", FAKE_INGRESS="1")
    assert run.code == 0, run.stderr
    assert "before: live" in run.stderr


# ---------------------------------------------------------------------------
# pause
# ---------------------------------------------------------------------------


def test_pause_deletes_the_ingress_first_then_scales_to_zero(workload) -> None:
    run = workload("pause", FAKE_REPLICAS="1", FAKE_INGRESS="1")
    assert run.code == 0, run.stderr
    assert run.changes() == [
        f"kubectl -n avivops delete -f {INGRESS} --ignore-not-found --timeout=5m",
        "kubectl -n avivops scale deployment avivops --replicas=0",
    ]
    assert run.curls == []
    assert "Paused AvivOps (was **live**)" in run.summary


def test_pause_still_scales_when_deleting_the_ingress_fails(workload) -> None:
    run = workload("pause", FAKE_REPLICAS="1", FAKE_INGRESS="1", FAKE_DELETE_RC="1")
    assert run.code == 1
    assert run.kubectl("scale deployment avivops --replicas=0")
    assert "pause incomplete" in run.stderr


def test_pause_fails_when_scaling_fails(workload) -> None:
    run = workload("pause", FAKE_REPLICAS="1", FAKE_INGRESS="1", FAKE_SCALE_RC="1")
    assert run.code == 1
    assert run.kubectl(" delete ")


def test_pause_without_a_deployment_only_removes_the_ingress(workload) -> None:
    run = workload("pause", FAKE_INGRESS="1")
    assert run.code == 0, run.stderr
    assert run.changes() == [f"kubectl -n avivops delete -f {INGRESS} --ignore-not-found --timeout=5m"]


def test_pause_dry_run_is_server_side_only(workload) -> None:
    run = workload("pause", "--dry-run", FAKE_REPLICAS="1", FAKE_INGRESS="1")
    assert run.code == 0, run.stderr
    assert run.changes() == [
        f"kubectl -n avivops delete --dry-run=server -f {INGRESS} --ignore-not-found --timeout=5m",
        "kubectl -n avivops scale deployment avivops --replicas=0 --dry-run=server",
    ]


# ---------------------------------------------------------------------------
# Usage and policy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("args", [(), ("start",), ("status", "--dry-run"), ("pause", "--force"), ("resume", "--dry-run", "x")])
def test_bad_usage_exits_2_without_calling_kubectl(workload, args: tuple[str, ...]) -> None:
    run = workload(*args, FAKE_REPLICAS="0")
    assert run.code == 2
    assert run.calls == []


def test_the_script_never_touches_the_image_or_other_manifests() -> None:
    text = SCRIPT.read_text()
    assert "set image" not in text and "30-deployment" not in text
    assert "deploy/k8s/ " not in text and '"$K8S_DIR"' not in text
    assert text.startswith("#!/usr/bin/env bash") and "set -euo pipefail" in text
    assert os.access(SCRIPT, os.X_OK)
