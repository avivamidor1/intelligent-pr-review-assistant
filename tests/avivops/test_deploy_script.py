"""AvivOps M8.5: deploy/deploy.sh keeps the paused or live state. Offline.

docs/avivops/phase-1/12-m8-plan.md decision 3. The script runs for real (bash), against a fake
`kubectl` and a fake `curl` on PATH that record every call and play back a given cluster state:
the Deployment's replicas (or none), whether the Ingress exists, the rollout's exit code, and
what the public endpoint answers. Nothing reaches a cluster or the network.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy" / "deploy.sh"
K8S_DIR = ROOT / "deploy" / "k8s"
IMAGE = "us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:0123456789ab"
OTHER_FILES = sorted(p.name for p in K8S_DIR.glob("*.yaml") if p.name not in {"30-deployment.yaml", "60-ingress.yaml"})

FAKE_KUBECTL = r"""#!/usr/bin/env bash
echo "kubectl $*" >>"$FAKE_LOG"
case "$*" in
    *"get deployment avivops"*"{.spec.replicas}"*)
        printf '%s' "${FAKE_REPLICAS:-}" ;;
    *"get ingress avivops"*)
        if [ "${FAKE_INGRESS:-0}" = 1 ]; then printf 'ingress.networking.k8s.io/avivops'; fi ;;
    *"set image --local"*)
        # Like kubectl: nothing at all when the file already names this image.
        prev=""; file=""; img=""
        for arg in "$@"; do
            [ "$prev" = "-f" ] && file=$arg
            case "$arg" in avivops=*) img=${arg#avivops=} ;; esac
            prev=$arg
        done
        grep -q "image: $img\$" "$file" || printf 'kind: Deployment\nimage: %s\n' "$img" ;;
    *"apply"*"-f -"*)
        cat >"$FAKE_DIR/stdin" ;;
    *"rollout status"*)
        exit "${FAKE_ROLLOUT_RC:-0}" ;;
    *"{.spec.template.spec.containers[0].image}"*)
        printf '%s' "${FAKE_TEMPLATE_IMAGE:-$(sed -n 's/^ *image: //p' "$FAKE_DIR/stdin" | head -n 1)}" ;;
esac
"""

FAKE_CURL = r"""#!/usr/bin/env bash
echo "curl $*" >>"$FAKE_LOG"
case "$*" in
    *"-X POST"*) printf '%s' "${FAKE_WEBHOOK:-401}" ;;
    *"/healthz"*) printf '%s' "${FAKE_HEALTHZ:-200}" ;;
esac
"""


@dataclass
class Run:
    code: int
    calls: list[str]
    output: str
    stdin: str

    def kubectl(self, fragment: str) -> list[str]:
        return [c for c in self.calls if c.startswith("kubectl") and fragment in c]

    def applied_files(self) -> list[str]:
        return [Path(c.split(" -f ")[1].split()[0]).name for c in self.kubectl(" apply ") if " -f -" not in c]

    @property
    def curls(self) -> list[str]:
        return [c for c in self.calls if c.startswith("curl")]


@pytest.fixture
def deploy(tmp_path: Path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("kubectl", FAKE_KUBECTL), ("curl", FAKE_CURL)):
        path = bin_dir / name
        path.write_text(body)
        path.chmod(0o755)

    def run(*args: str, **state: str) -> Run:
        log = tmp_path / "calls.log"
        log.write_text("")
        (tmp_path / "stdin").write_text("")
        env = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "FAKE_LOG": str(log),
            "FAKE_DIR": str(tmp_path),
            "AVIVOPS_HTTPS_ATTEMPTS": "2",
            "AVIVOPS_HTTPS_DELAY_S": "0",
            **state,
        }
        done = subprocess.run([str(DEPLOY), *args], env=env, capture_output=True, text=True, timeout=30)
        return Run(done.returncode, log.read_text().splitlines(), done.stdout + done.stderr, (tmp_path / "stdin").read_text())

    return run


def _never_touches_the_lb_or_the_whole_directory(run: Run) -> None:
    assert not run.kubectl(" delete ")
    assert all(not c.rstrip().endswith("/k8s") and "/k8s/ " not in c for c in run.kubectl(" apply "))


def test_paused_stays_paused_after_a_verified_rollout(deploy) -> None:
    run = deploy(IMAGE, FAKE_REPLICAS="0")
    assert run.code == 0, run.output
    assert run.applied_files() == OTHER_FILES  # no 30 file as is, no Ingress
    assert run.kubectl(f"set image --local -f {K8S_DIR}/30-deployment.yaml avivops={IMAGE} -o yaml")
    assert f"image: {IMAGE}" in run.stdin
    assert run.kubectl("rollout status deployment avivops --timeout=5m")
    assert run.calls[-1] == "kubectl -n avivops scale deployment avivops --replicas=0"
    assert not run.curls
    _never_touches_the_lb_or_the_whole_directory(run)


def test_the_bootstrap_tag_applies_the_file_itself(deploy) -> None:
    # kubectl set image --local prints nothing for an unchanged image (seen against the cluster).
    manifest = (K8S_DIR / "30-deployment.yaml").read_text(encoding="utf-8")
    bootstrap = next(line.split("image: ")[1] for line in manifest.splitlines() if " image: " in line)
    run = deploy(bootstrap, FAKE_REPLICAS="0")
    assert run.code == 0, run.output
    assert run.stdin.strip() == manifest.strip()
    assert run.calls[-1].endswith("scale deployment avivops --replicas=0")


def test_a_missing_deployment_counts_as_paused(deploy) -> None:
    run = deploy(IMAGE)  # FAKE_REPLICAS unset: `get --ignore-not-found` prints nothing
    assert run.code == 0, run.output
    assert run.calls[-1].endswith("scale deployment avivops --replicas=0")


def test_live_stays_live_and_the_public_endpoint_is_checked(deploy) -> None:
    run = deploy(IMAGE, FAKE_REPLICAS="1", FAKE_INGRESS="1")
    assert run.code == 0, run.output
    assert run.applied_files() == [*OTHER_FILES, "60-ingress.yaml"]
    assert not run.kubectl(" scale ")
    assert any("https://api.avivops.com/healthz" in c for c in run.curls)
    assert any("-X POST https://api.avivops.com/webhooks/github" in c for c in run.curls)
    _never_touches_the_lb_or_the_whole_directory(run)


def test_short_break_keeps_the_ingress_and_zero_replicas(deploy) -> None:
    run = deploy(IMAGE, FAKE_REPLICAS="0", FAKE_INGRESS="1")
    assert run.code == 0, run.output
    assert "60-ingress.yaml" in run.applied_files()
    assert run.calls[-1].endswith("scale deployment avivops --replicas=0")
    assert not run.curls


def test_a_failed_rollout_while_paused_still_scales_back_to_zero(deploy) -> None:
    run = deploy(IMAGE, FAKE_REPLICAS="0", FAKE_ROLLOUT_RC="1")
    assert run.code != 0
    assert run.calls[-1].endswith("scale deployment avivops --replicas=0")


def test_a_failed_rollout_while_live_fails_without_scaling(deploy) -> None:
    run = deploy(IMAGE, FAKE_REPLICAS="1", FAKE_INGRESS="1", FAKE_ROLLOUT_RC="1")
    assert run.code != 0
    assert not run.kubectl(" scale ") and not run.curls


def test_live_fails_when_https_never_answers_200(deploy) -> None:
    run = deploy(IMAGE, FAKE_REPLICAS="1", FAKE_INGRESS="1", FAKE_HEALTHZ="502")
    assert run.code == 1
    assert "answered 502, not 200" in run.output
    assert len([c for c in run.curls if "/healthz" in c]) == 2  # AVIVOPS_HTTPS_ATTEMPTS


def test_live_fails_when_an_unsigned_webhook_is_accepted(deploy) -> None:
    run = deploy(IMAGE, FAKE_REPLICAS="1", FAKE_INGRESS="1", FAKE_WEBHOOK="202")
    assert run.code == 1 and "not 401" in run.output


def test_fails_when_the_deployment_names_another_image(deploy) -> None:
    run = deploy(IMAGE, FAKE_REPLICAS="0", FAKE_TEMPLATE_IMAGE=IMAGE.replace("0123456789ab", "ffffffffffff"))
    assert run.code == 1
    assert run.calls[-1].endswith("scale deployment avivops --replicas=0")


@pytest.mark.parametrize(("replicas", "ingress"), [("0", "0"), ("1", "1")])
def test_dry_run_only_runs_server_dry_runs(deploy, replicas: str, ingress: str) -> None:
    run = deploy("--dry-run", IMAGE, FAKE_REPLICAS=replicas, FAKE_INGRESS=ingress)
    assert run.code == 0, run.output
    applies = run.kubectl(" apply ")
    assert applies and all("--dry-run=server" in c for c in applies)
    assert ("60-ingress.yaml" in run.applied_files()) == (ingress == "1")
    assert not run.kubectl(" scale ") and not run.kubectl("rollout") and not run.curls


@pytest.mark.parametrize(
    "image",
    [
        "us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:latest",
        "us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:0123456",  # short SHA
        "docker.io/someone/avivops:0123456789ab",
        "",
    ],
)
def test_rejects_anything_but_our_image_with_a_sha_tag(deploy, image: str) -> None:
    run = deploy(image)
    assert run.code != 0
    assert not run.calls  # rejected before any kubectl call


def test_script_is_executable_and_strict() -> None:
    assert os.access(DEPLOY, os.X_OK)
    text = DEPLOY.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n") and "set -euo pipefail" in text
    assert "trap restore_paused EXIT" in text
