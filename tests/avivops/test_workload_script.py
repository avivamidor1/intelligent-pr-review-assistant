"""AvivOps M9.2, M16.1: deploy/workload.sh reads, pauses, resumes and verifies the workload. Offline.

docs/avivops/phase-2/10-m16-plan.md decision 5 (Helm); docs/avivops/phase-1/13-m9-plan.md
decision 4 (the stable-HTTPS wait). The script runs for real (bash) against a fake `helm`,
`kubectl` and `curl` on PATH that record every call and play back a given state: the
Deployment's replicas (unset = no Deployment), whether the Ingress exists, exit codes, and after
how many attempts the public endpoint answers 200. Nothing reaches a cluster or the network.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from test_helm_chart import _helm

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "workload.sh"
CHART = ROOT / "deploy" / "helm" / "avivops"
VALUES = ROOT / "deploy" / "helm" / "values-production.yaml"
IMAGE = "us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:0123456789ab"

# Exactly what the script may ask Helm for: the release's own values, only `live` changed.
UPGRADE = f"helm upgrade avivops {CHART} -n avivops --reuse-values --set live={{live}} --force-conflicts --description {{what}} (workload.sh)"
RESUME = UPGRADE.format(live="true", what="resume") + " --rollback-on-failure --wait --timeout 5m"
PAUSE = UPGRADE.format(live="false", what="pause") + " --wait --timeout 5m"
INGRESS_GONE = "kubectl -n avivops wait --for=delete ingress/avivops --timeout=5m"

# Prints like the real one, so a test can tell if that reached stdout.
FAKE_HELM = r"""#!/usr/bin/env bash
echo "helm $*" >>"$FAKE_LOG"
echo 'Release "avivops" has been upgraded.'
exit "${FAKE_HELM_RC:-0}"
"""

FAKE_KUBECTL = r"""#!/usr/bin/env bash
echo "kubectl $*" >>"$FAKE_LOG"
case "$*" in
    *"get deployment avivops"*"{.spec.replicas}"*)
        printf '%s' "${FAKE_REPLICAS:-}" ;;
    *"get ingress avivops"*)
        if [ "${FAKE_INGRESS:-0}" = 1 ]; then printf 'ingress.networking.k8s.io/avivops'; fi ;;
    *"{.spec.template.spec.containers[0].image}"*)
        printf '%s' "$FAKE_IMAGE" ;;
    *" delete "*) exit "${FAKE_DELETE_RC:-0}" ;;
    *" scale "*) exit "${FAKE_SCALE_RC:-0}" ;;
    *" wait "*) exit "${FAKE_WAIT_RC:-0}" ;;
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
        """Every call that isn't a plain read or wait, in order."""
        return [c for c in self.calls if not c.startswith("curl") and " get " not in c and " wait " not in c]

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
    for name, body in (("helm", FAKE_HELM), ("kubectl", FAKE_KUBECTL), ("curl", FAKE_CURL)):
        path = bin_dir / name
        path.write_text(body)
        path.chmod(0o755)

    def run(*args: str, script: Path = SCRIPT, **state: str) -> Run:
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
        done = subprocess.run([str(script), *args], env=env, capture_output=True, text=True, timeout=30)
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


def test_resume_upgrades_the_release_to_live_and_waits_for_a_stable_endpoint(workload) -> None:
    run = workload("resume", FAKE_REPLICAS="0", FAKE_HEALTHZ_SEQ="502 502 200")
    assert run.code == 0, run.stderr
    assert run.changes() == [RESUME]
    # Two 502s (no webhook tried), then three good rounds of /healthz + unsigned webhook.
    assert run.endpoints == ["healthz", "healthz", *["healthz", "webhook"] * 3]
    assert all("https://api.avivops.com/healthz" in c for c in run.curls if "/healthz" in c)
    assert run.curls[-1].endswith("-X POST https://api.avivops.com/webhooks/github")
    assert "live: /healthz 200 and unsigned webhook 401, 3 rounds in a row" in run.stderr
    assert "Resumed AvivOps (was **paused**)" in run.summary
    assert run.stdout == ""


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
    assert run.changes() == [RESUME]  # restoring the state is the caller's job (e2e.yml's restore)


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


def test_resume_fails_when_helm_does_before_any_curl(workload) -> None:
    run = workload("resume", FAKE_REPLICAS="0", FAKE_HELM_RC="1")
    assert run.code != 0
    assert run.curls == [] and run.changes() == [RESUME]  # Helm rolled back; nothing else is touched


def test_resume_refuses_without_a_deployment(workload) -> None:
    run = workload("resume")
    assert run.code == 1
    assert "deploy first" in run.stderr
    assert run.changes() == []


def test_resume_dry_run_is_server_side_only(workload) -> None:
    run = workload("resume", "--dry-run", FAKE_REPLICAS="0")
    assert run.code == 0, run.stderr
    assert run.changes() == [UPGRADE.format(live="true", what="resume") + " --dry-run=server"]
    assert run.curls == [] and run.summary == ""


def test_resume_when_live_is_harmless(workload) -> None:
    run = workload("resume", FAKE_REPLICAS="1", FAKE_INGRESS="1")
    assert run.code == 0, run.stderr
    assert "before: live" in run.stderr


# ---------------------------------------------------------------------------
# pause
# ---------------------------------------------------------------------------


def test_pause_upgrades_the_release_to_paused_then_waits_for_the_ingress_to_go(workload) -> None:
    run = workload("pause", FAKE_REPLICAS="1", FAKE_INGRESS="1")
    assert run.code == 0, run.stderr
    assert run.changes() == [PAUSE]  # no --rollback-on-failure: that would go back to live
    assert run.calls[-1] == INGRESS_GONE and run.calls[-2] == PAUSE  # Helm doesn't wait for deletions
    assert run.curls == [] and run.stdout == ""
    assert run.summary == "Paused AvivOps (was **live**)\n"


def test_pause_fails_when_the_ingress_doesnt_go(workload) -> None:
    run = workload("pause", FAKE_REPLICAS="1", FAKE_INGRESS="1", FAKE_WAIT_RC="1")
    assert run.code == 1
    assert "the load balancer may still be up" in run.stderr and "pause incomplete" in run.stderr
    assert run.summary == ""


def test_pause_falls_back_to_kubectl_when_helm_fails_and_still_reports_it(workload) -> None:
    """A release left pending by a killed job must not keep the load balancer billing."""
    run = workload("pause", FAKE_REPLICAS="1", FAKE_INGRESS="1", FAKE_HELM_RC="1")
    assert run.code == 1  # red, so the release gets repaired
    assert run.changes() == [
        PAUSE,
        "kubectl -n avivops delete ingress avivops --ignore-not-found --timeout=5m",
        "kubectl -n avivops scale deployment avivops --replicas=0",
    ]
    assert "paused with kubectl; the Helm release still needs a repair" in run.stderr
    assert "**the Helm release needs a repair**" in run.summary


@pytest.mark.parametrize("broken", ["FAKE_DELETE_RC", "FAKE_SCALE_RC"])
def test_the_fallback_tries_both_steps_and_says_when_one_failed(workload, broken: str) -> None:
    run = workload("pause", FAKE_REPLICAS="1", FAKE_INGRESS="1", FAKE_HELM_RC="1", **{broken: "1"})
    assert run.code == 1
    assert run.kubectl(" delete ingress ") and run.kubectl(" scale deployment ")
    assert "pause incomplete" in run.stderr
    assert "paused with kubectl" not in run.stderr and run.summary == ""


def test_the_fallback_without_a_deployment_only_removes_the_ingress(workload) -> None:
    run = workload("pause", FAKE_INGRESS="1", FAKE_HELM_RC="1")
    assert run.code == 1
    assert run.kubectl(" delete ingress ") and not run.kubectl(" scale ")


@pytest.mark.parametrize("helm_rc", ["0", "1"])
def test_pause_dry_run_is_server_side_only(workload, helm_rc: str) -> None:
    run = workload("pause", "--dry-run", FAKE_REPLICAS="1", FAKE_INGRESS="1", FAKE_HELM_RC=helm_rc)
    assert run.code == int(helm_rc)
    assert run.changes() == [UPGRADE.format(live="false", what="pause") + " --dry-run=server"]  # never the fallback
    assert not run.kubectl(" wait ")


# ---------------------------------------------------------------------------
# declared and verify: what Git says
# ---------------------------------------------------------------------------


@pytest.fixture
def declare(tmp_path: Path):
    """A copy of the script beside a values file with the given `live` lines."""

    def make(lines: str) -> Path:
        deploy = tmp_path / "deploy"
        (deploy / "helm").mkdir(parents=True)
        shutil.copy(SCRIPT, deploy / "workload.sh")
        rest = [line for line in VALUES.read_text().splitlines() if not line.startswith("live:")]
        (deploy / "helm" / "values-production.yaml").write_text("\n".join([lines, *rest]) + "\n")
        return deploy / "workload.sh"

    return make


@pytest.mark.parametrize(
    ("lines", "expected"),
    [("live: true", "live"), ("live: false", "paused"), ("live: true  # demo until Friday", "live")],
)
def test_declared_prints_what_git_says_without_the_cluster(workload, declare, lines: str, expected: str) -> None:
    run = workload("declared", script=declare(lines))
    assert run.code == 0, run.stderr
    assert run.stdout == f"{expected}\n" and run.calls == []


def test_declared_reads_the_real_values_file(workload) -> None:
    run = workload("declared")
    assert run.code == 0, run.stderr
    assert run.stdout in ("live\n", "paused\n")


@pytest.mark.parametrize(
    "lines", ["", "live:", "live: yes", 'live: "true"', "live: True", "live : true", "live: true\nlive: false", "live: truefalse"]
)
def test_an_unclear_declaration_is_an_error_and_changes_nothing(workload, declare, lines: str) -> None:
    script = declare(lines)
    for command in ("declared", "verify"):
        run = workload(command, script=script, FAKE_REPLICAS="0")
        assert run.code == 1 and run.stdout == "" and run.calls == []
        assert "expected exactly one" in run.stderr


def test_verify_paused_waits_for_the_ingress_to_go(workload, declare) -> None:
    run = workload("verify", script=declare("live: false"), FAKE_REPLICAS="0")
    assert run.code == 0, run.stderr
    assert run.calls[0] == INGRESS_GONE  # before the state is read
    assert run.changes() == [] and run.curls == []
    assert run.summary == "Workload: **paused**, as declared in Git\n"


def test_verify_paused_fails_when_the_ingress_stays(workload, declare) -> None:
    run = workload("verify", script=declare("live: false"), FAKE_REPLICAS="0", FAKE_WAIT_RC="1")
    assert run.code == 1 and run.summary == ""


def test_verify_live_needs_the_stable_endpoint(workload, declare) -> None:
    script = declare("live: true")
    good = workload("verify", script=script, FAKE_REPLICAS="1", FAKE_INGRESS="1", FAKE_WEBHOOK_SEQ="404 401")
    assert good.code == 0, good.stderr
    assert good.count("webhook") == 4 and good.changes() == [] and not good.kubectl(" wait ")
    assert good.summary == "Workload: **live**, as declared in Git\n"
    bad = workload("verify", script=script, FAKE_REPLICAS="1", FAKE_INGRESS="1", FAKE_HEALTHZ_SEQ="502")
    assert bad.code == 1 and bad.summary == ""


@pytest.mark.parametrize(
    ("lines", "cluster"),
    [("live: false", {"FAKE_REPLICAS": "1"}), ("live: true", {"FAKE_REPLICAS": "0", "FAKE_INGRESS": "1"}), ("live: false", {})],
)
def test_verify_fails_when_the_cluster_isnt_what_git_says(workload, declare, lines: str, cluster: dict[str, str]) -> None:
    run = workload("verify", script=declare(lines), **cluster)
    assert run.code == 1 and run.summary == ""
    assert "Git says" in run.stderr


# ---------------------------------------------------------------------------
# Usage and policy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("start",),
        ("status", "--dry-run"),
        ("declared", "--dry-run"),
        ("verify", "--dry-run"),
        ("pause", "--force"),
        ("resume", "--dry-run", "x"),
    ],
)
def test_bad_usage_exits_2_without_calling_anything(workload, args: tuple[str, ...]) -> None:
    run = workload(*args, FAKE_REPLICAS="0")
    assert run.code == 2
    assert run.calls == []


def test_every_helm_flag_exists_in_the_pinned_helm() -> None:
    # The fake accepts anything; the real `helm upgrade --help` (offline) doesn't.
    known = set(re.findall(r"--[a-z][a-z-]+", _helm("upgrade", "--help").stdout))
    used = set(re.findall(r"--[a-z][a-z-]+", f"{RESUME} {PAUSE} --dry-run"))
    assert len(used) >= 8 and used <= known


def test_the_script_never_touches_the_image_or_applies_manifests() -> None:
    text = SCRIPT.read_text()
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "image.tag" not in code and "set image" not in code
    assert "kubectl apply" not in code and "k8s/" not in code
    assert "uninstall" not in code and "--install" not in code
    assert text.startswith("#!/usr/bin/env bash") and "set -euo pipefail" in text
    assert os.access(SCRIPT, os.X_OK)
