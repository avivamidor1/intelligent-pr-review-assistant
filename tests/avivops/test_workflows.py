"""AvivOps M8.2: policy checks on the GitHub Actions workflows in .github/workflows/. Offline.

docs/avivops/phase-1/12-m8-plan.md decisions 2, 6 and 11: CI needs no secrets and no cloud
access; every action is pinned to a full commit SHA; no permissions by default; checkout
doesn't keep the token; no `pull_request_target`; CI runs ruff on the whole repository, the
offline tests, and the container smoke test on a linux/amd64 build.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml
from packaging.requirements import Requirement
from test_helm_chart import _helm

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = ROOT / ".github" / "workflows"
SMOKE_TEST = ROOT / "deploy" / "smoke-test.sh"
PRODUCTION = yaml.safe_load((ROOT / "deploy" / "helm" / "values-production.yaml").read_text(encoding="utf-8"))

# `owner/repo@<40-hex SHA> # vX.Y.Z`, or a local reusable workflow (`./.github/workflows/…`).
PINNED_ACTION = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
VERSION_COMMENT = re.compile(r"uses:\s*\S+@[0-9a-f]{40}\s+#\s*v\d+(\.\d+)*\s*$")


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


WORKFLOWS = {path.name: _load(path) for path in sorted(WORKFLOWS_DIR.glob("*.yml"))}


def _triggers(workflow: dict[str, Any]) -> dict[str, Any]:
    # PyYAML (YAML 1.1) reads the bare key `on` as the boolean True.
    triggers = workflow.get("on", workflow.get(True))
    return triggers if isinstance(triggers, dict) else {name: None for name in triggers}


def _steps(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    return [step for job in workflow["jobs"].values() for step in job.get("steps", [])]


@pytest.fixture(scope="module")
def ci() -> dict[str, Any]:
    return WORKFLOWS["ci.yml"]


def test_ci_workflow_exists() -> None:
    assert "ci.yml" in WORKFLOWS


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_no_permissions_by_default_and_every_job_states_its_own(name: str) -> None:
    workflow = WORKFLOWS[name]
    assert workflow["permissions"] == {}
    for job_name, job in workflow["jobs"].items():
        if "uses" in job:  # a reusable-workflow call: the called workflow sets its own
            continue
        assert "permissions" in job, f"{name}: job {job_name} must state its permissions"


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_no_pull_request_target(name: str) -> None:
    assert "pull_request_target" not in _triggers(WORKFLOWS[name])


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_actions_are_pinned_to_a_commit_sha_with_the_version_noted(name: str) -> None:
    for step in _steps(WORKFLOWS[name]):
        if "uses" in step:
            assert PINNED_ACTION.fullmatch(step["uses"]), f"{name}: pin {step['uses']} to a full SHA"
    text = (WORKFLOWS_DIR / name).read_text(encoding="utf-8")
    for line in text.splitlines():
        if re.search(r"uses:\s*[\w.-]+/[\w./-]+@", line):
            assert VERSION_COMMENT.search(line), f"{name}: add '# vX.Y.Z' after the SHA: {line.strip()}"


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_checkout_keeps_no_credentials(name: str) -> None:
    for step in _steps(WORKFLOWS[name]):
        if step.get("uses", "").startswith("actions/checkout@"):
            assert step.get("with", {}).get("persist-credentials") is False


def test_ci_runs_on_pull_requests_and_can_be_called(ci: dict[str, Any]) -> None:
    triggers = _triggers(ci)
    assert set(triggers) == {"pull_request", "workflow_dispatch", "workflow_call"}
    assert triggers["pull_request"] == {"branches": ["main"]}


def test_ci_needs_no_secrets_and_only_reads_the_repository(ci: dict[str, Any]) -> None:
    text = (WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8")
    assert "secrets." not in text and "vars." not in text
    # Since M14 (08-m14-plan.md decision 3) the infra job alone may plan production, read-only,
    # through infra.yml; every other CI job only reads the repository.
    for name, job in ci["jobs"].items():
        if name == "infra":
            assert job["uses"] == "./.github/workflows/infra.yml"
            assert job["with"] == {"mode": "plan"}
            assert job["permissions"] == {"contents": "read", "id-token": "write"}
        else:
            assert job["permissions"] == {"contents": "read"}
    # Nothing that could make a paid call or reach the cloud.
    for word in ("ANTHROPIC_API_KEY", "JEV_API_KEY", "LANGFUSE_", "gcloud", "kubectl", "docker push"):
        assert word not in text


def test_ci_lints_the_whole_repository_and_runs_the_tests(ci: dict[str, Any]) -> None:
    runs = [step.get("run", "") for step in ci["jobs"]["lint-test"]["steps"]]
    assert "uv sync --frozen" in runs
    assert "uv run ruff check ." in runs
    assert any(run.startswith("uv run pytest") for run in runs)


def test_ci_uses_the_dockerfiles_uv_version(ci: dict[str, Any]) -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    docker_uv = re.search(r"ghcr\.io/astral-sh/uv:(\d+\.\d+\.\d+)", dockerfile)
    assert docker_uv
    setup_uv = [s for s in ci["jobs"]["lint-test"]["steps"] if s.get("uses", "").startswith("astral-sh/setup-uv@")]
    assert len(setup_uv) == 1 and setup_uv[0]["with"]["version"] == docker_uv.group(1)


def test_the_dockerfiles_uv_builds_the_package_with_its_bundled_backend() -> None:
    # Outside the range, uv downloads an unlocked `uv_build` from PyPI on every image build.
    docker_uv = re.search(r"ghcr\.io/astral-sh/uv:(\d+\.\d+\.\d+)", (ROOT / "Dockerfile").read_text(encoding="utf-8"))
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    (backend,) = [Requirement(r) for r in pyproject["build-system"]["requires"]]
    assert docker_uv and backend.name == "uv_build"
    assert backend.specifier.contains(docker_uv.group(1))


def test_ci_installs_the_pinned_helm_before_the_tests(ci: dict[str, Any]) -> None:
    # M15: the chart tests need Helm, in the version they check on the laptop too.
    chart_tests = (ROOT / "tests" / "avivops" / "test_helm_chart.py").read_text(encoding="utf-8")
    pinned = re.search(r'^HELM_VERSION = "(v\d+\.\d+\.\d+)"', chart_tests, re.MULTILINE)
    assert pinned
    steps = ci["jobs"]["lint-test"]["steps"]
    (setup,) = [i for i, step in enumerate(steps) if step.get("uses", "").startswith("azure/setup-helm@")]
    (tests,) = [i for i, step in enumerate(steps) if step.get("run", "").startswith("uv run pytest")]
    assert setup < tests
    # Everywhere the same Helm as the one tested, from the same action.
    everywhere = [s for w in WORKFLOWS.values() for s in _steps(w) if s.get("uses", "").startswith("azure/setup-helm@")]
    assert len(everywhere) >= 2 and {s["uses"] for s in everywhere} == {steps[setup]["uses"]}
    for step in everywhere:
        assert step["with"] == {"version": pinned.group(1), "checksum-policy": "required"}


def test_ci_builds_for_amd64_and_runs_the_smoke_test(ci: dict[str, Any]) -> None:
    runs = [step.get("run", "") for step in ci["jobs"]["image"]["steps"]]
    build = [run for run in runs if run.startswith("docker build")]
    assert len(build) == 1 and "--platform linux/amd64" in build[0]
    tag = build[0].split("-t ")[1].split()[0]
    assert f"deploy/smoke-test.sh {tag}" in runs


def test_smoke_test_is_executable_and_strict() -> None:
    assert os.access(SMOKE_TEST, os.X_OK)
    text = SMOKE_TEST.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text
    # The same hardening as the GKE pod spec, and the secrets as read-only files.
    for flag in ("--read-only", "--cap-drop ALL", "--security-opt no-new-privileges", ":/run/secrets/avivops:ro"):
        assert flag in text
    assert "trap cleanup EXIT" in text


# A reader that stops early (grep -q, grep -m, head) makes the writer die of SIGPIPE; under
# `set -o pipefail` the pipeline then fails although the match was found. That failed the
# smoke test of the M9.7a merge's deploy (12 of 500 tries locally).
EARLY_EXIT_READER = re.compile(r"\|\s*(grep\s+(-\w*[qm]\w*|--quiet|--max-count)\b|head\b)")


@pytest.mark.parametrize("script", sorted(p.name for p in (ROOT / "deploy").glob("*.sh")))
def test_no_pipe_into_an_early_exit_reader_under_pipefail(script: str) -> None:
    text = (ROOT / "deploy" / script).read_text(encoding="utf-8")
    assert "set -euo pipefail" in text
    for number, line in enumerate(text.splitlines(), start=1):
        code = line.split("#", 1)[0]
        if EARLY_EXIT_READER.search(code):
            assert "|| true" in code, f"{script}:{number}: read into a variable first: {line.strip()}"


def test_nothing_applies_manifests_outside_helm() -> None:
    # M16's acceptance: Helm is the only way objects are changed (10-m16-plan.md).
    scripts = list((ROOT / "deploy").glob("*.sh"))
    assert scripts
    for path in [*scripts, *WORKFLOWS_DIR.glob("*.yml")]:
        code = "\n".join(line.split("#", 1)[0] for line in path.read_text(encoding="utf-8").splitlines())
        assert not re.search(r"kubectl\b.*\b(apply|create|replace|set image)\b", code), path.name
        assert "helm uninstall" not in code and "--take-ownership" not in code, path.name


def test_the_early_exit_pattern_catches_the_m97_line() -> None:
    m97 = 'docker logs "$name" 2>&1 | grep -q \'"worker queue stopped"\' || fail "no line"'
    assert EARLY_EXIT_READER.search(m97)
    assert not EARLY_EXIT_READER.search("""grep -qF '"worker queue stopped"' <<<"$logs" || fail x""")


# --- M8.3: base images pinned by digest, Dependabot updates -------------------------------------

DEPENDABOT = ROOT / ".github" / "dependabot.yml"
PINNED_FROM = re.compile(r"^FROM\s+(\S+?):([\w.-]+)@sha256:[0-9a-f]{64}\s+AS\s+\S+$")


def _from_lines() -> list[str]:
    lines = (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.startswith("FROM ")]


def test_external_base_images_are_pinned_by_tag_and_digest() -> None:
    stages = set()
    for line in _from_lines():
        name = line.split()[1]
        if name in stages:  # a stage built on an earlier, already pinned stage
            continue
        assert PINNED_FROM.fullmatch(line), f"pin by tag and digest: {line}"
        stages.add(line.split()[-1])
    assert {"python-base", "uv"} <= stages


def test_no_variable_from_lines() -> None:
    # Dependabot reads literal FROM lines; an ARG-named image would silently stop being updated.
    assert all("$" not in line for line in _from_lines())


def test_dependabot_updates_docker_and_actions_only() -> None:
    config = yaml.safe_load(DEPENDABOT.read_text(encoding="utf-8"))
    assert config["version"] == 2
    ecosystems = {update["package-ecosystem"]: update for update in config["updates"]}
    assert set(ecosystems) == {"docker", "github-actions"}  # Python dependencies stay manual
    for update in ecosystems.values():
        assert update["directory"] == "/" and update["schedule"]["interval"] == "weekly"
    ignored = {rule["dependency-name"]: rule["update-types"] for rule in ecosystems["docker"]["ignore"]}
    assert set(ignored["python"]) == {"version-update:semver-major", "version-update:semver-minor"}


# --- M8.5: deploy.yml ---------------------------------------------------------------------------

DEPLOY_PATHS = {
    "src/**",
    "pyproject.toml",
    "uv.lock",
    "Dockerfile",
    ".dockerignore",
    "deploy/**",
    ".github/workflows/ci.yml",
    ".github/workflows/deploy.yml",
    # M14 (08-m14-plan.md decision 2): the infrastructure (deploy/** already covers the alert JSON).
    "infra/**",
    ".github/workflows/infra.yml",
}


@pytest.fixture(scope="module")
def deploy() -> dict[str, Any]:
    return WORKFLOWS["deploy.yml"]


def _step(job: dict[str, Any], prefix: str) -> dict[str, Any]:
    found = [s for s in job["steps"] if s.get("uses", "").startswith(prefix) or s.get("name", "").startswith(prefix)]
    assert len(found) == 1, prefix
    return found[0]


def test_deploy_runs_on_main_for_image_or_manifest_changes_and_on_demand(deploy: dict[str, Any]) -> None:
    triggers = _triggers(deploy)
    assert set(triggers) == {"push", "workflow_dispatch"}
    assert triggers["push"]["branches"] == ["main"]
    assert set(triggers["push"]["paths"]) == DEPLOY_PATHS  # a docs-only merge doesn't deploy


def test_deploys_never_overlap_or_get_cancelled(deploy: dict[str, Any]) -> None:
    assert deploy["concurrency"] == {"group": "deploy-production", "cancel-in-progress": False}


def test_ci_gates_the_deploy(deploy: dict[str, Any]) -> None:
    assert deploy["jobs"]["ci"]["uses"] == "./.github/workflows/ci.yml"
    # id-token only because ci.yml's infra job may request it (a nested job can't exceed its caller).
    assert deploy["jobs"]["ci"]["permissions"] == {"contents": "read", "id-token": "write"}
    assert deploy["jobs"]["deploy"]["needs"] == ["ci", "changes", "infra-apply"]


def test_infrastructure_is_applied_before_the_deploy_and_a_failure_stops_it(deploy: dict[str, Any]) -> None:
    # 08-m14-plan.md decision 8: changes → infra-apply (only if the infrastructure changed) → deploy.
    # 10-m16-plan.md decision 7: the deploy only if the app or the chart changed.
    changes = deploy["jobs"]["changes"]
    assert changes["permissions"] == {"contents": "read", "actions": "read"}
    assert changes["outputs"] == {
        "infra": "${{ steps.compare.outputs.infra }}",
        "app": "${{ steps.compare.outputs.app }}",
    }
    assert _step(changes, "actions/checkout@")["with"]["fetch-depth"] == 0
    apply = deploy["jobs"]["infra-apply"]
    assert apply["uses"] == "./.github/workflows/infra.yml"
    assert apply["with"] == {"mode": "apply"}
    assert apply["needs"] == ["ci", "changes"]
    assert apply["if"] == "needs.changes.outputs.infra == 'true'"
    condition = " ".join(deploy["jobs"]["deploy"]["if"].split())
    assert condition == (
        "${{ !cancelled() && needs.ci.result == 'success' && needs.changes.result == 'success' "
        "&& needs.changes.outputs.app == 'true' "
        "&& (needs.infra-apply.result == 'success' || needs.infra-apply.result == 'skipped') }}"
    )


def _compare(deploy: dict[str, Any], tmp_path: Path, event: str, **answers: str) -> tuple[int, str, list[str]]:
    """Run the comparison step for real, with a fake `gh` and fake changed.sh scripts."""
    fake = '#!/usr/bin/env bash\necho "{0} $*" >>"$LOG"\n{1}\n'
    for name, body in (
        ("bin/gh", 'printf "%s" "${LAST-}"; exit "${GH_RC:-0}"'),
        ("infra/changed.sh", 'exit "${INFRA_RC:-0}"'),
        ("deploy/changed.sh", 'exit "${APP_RC:-0}"'),
    ):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(fake.format(name, body))
        path.chmod(0o755)
    (tmp_path / "log").write_text("")
    (tmp_path / "out").write_text("")
    env = {
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "LOG": str(tmp_path / "log"),
        "GITHUB_OUTPUT": str(tmp_path / "out"),
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_SHA": "headsha",
        "EVENT": event,
        **answers,
    }
    script = _step(deploy["jobs"]["changes"], "What changed")["run"]
    done = subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    return done.returncode, (tmp_path / "out").read_text(), (tmp_path / "log").read_text().splitlines()


@pytest.mark.parametrize(
    ("infra_rc", "app_rc", "expected"),
    [("0", "1", "infra=true\napp=false\n"), ("1", "0", "infra=false\napp=true\n"), ("1", "1", "infra=false\napp=false\n")],
)
def test_changes_compare_with_the_last_run_if_it_succeeded(
    deploy: dict[str, Any], tmp_path: Path, infra_rc: str, app_rc: str, expected: str
) -> None:
    code, out, calls = _compare(deploy, tmp_path, "push", LAST="success basesha", INFRA_RC=infra_rc, APP_RC=app_rc)
    assert (code, out) == (0, expected)
    assert "repos/o/r/actions/workflows/deploy.yml/runs?branch=main&status=completed&per_page=1" in calls[0]
    assert calls[1:] == ["infra/changed.sh basesha headsha", "deploy/changed.sh basesha headsha"]


@pytest.mark.parametrize("last", ["failure badsha", "cancelled badsha", "timed_out badsha", "null null", ""])
def test_after_a_run_that_did_not_succeed_everything_counts_as_changed(
    deploy: dict[str, Any], tmp_path: Path, last: str
) -> None:
    # 11-m17-plan.md decision 3: a revert makes the files equal to the last successful run's again,
    # while production may still have what the failed run applied. "null null": no earlier run.
    _, _, calls = _compare(deploy, tmp_path, "push", LAST=last)
    assert calls[1:] == ["infra/changed.sh  headsha", "deploy/changed.sh  headsha"]  # "" → both say "changed"


@pytest.mark.parametrize("script", ["infra/changed.sh", "deploy/changed.sh"])
def test_an_empty_base_counts_as_changed_in_the_real_scripts(script: str) -> None:
    done = subprocess.run([ROOT / script, "", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0 and "changed: yes" in done.stdout


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ('[{"conclusion": "success", "head_sha": "abc"}]', "success abc"),
        ('[{"conclusion": "failure", "head_sha": "abc"}]', "failure abc"),
        ("[]", "null null"),
    ],
)
def test_the_query_reads_the_last_runs_conclusion_and_commit(deploy: dict[str, Any], runs: str, expected: str) -> None:
    # `gh --jq` runs gojq; the same expression in jq, which prints a string raw with -r.
    if shutil.which("jq") is None:
        pytest.skip("jq isn't installed")
    found = re.search(r"--jq '([^']+)'", _step(deploy["jobs"]["changes"], "What changed")["run"])
    assert found
    done = subprocess.run(
        ["jq", "-r", found[1]], input=f'{{"workflow_runs": {runs}}}', capture_output=True, text=True, timeout=30
    )
    assert done.stdout.strip() == expected


@pytest.mark.parametrize("broken", [{"GH_RC": "1"}, {"INFRA_RC": "2"}, {"APP_RC": "2"}])
def test_an_error_while_comparing_fails_and_never_reads_as_no_change(
    deploy: dict[str, Any], tmp_path: Path, broken: dict[str, str]
) -> None:
    code, out, _ = _compare(deploy, tmp_path, "push", LAST="success basesha", **broken)
    assert code != 0 and out == ""


def test_a_manual_run_applies_and_deploys_everything(deploy: dict[str, Any], tmp_path: Path) -> None:
    assert _compare(deploy, tmp_path, "workflow_dispatch") == (0, "infra=true\napp=true\n", [])


# The only jobs that may request an OIDC token. In production (the environment is part of the
# WIF condition): deploy.yml and e2e.yml as github-deployer (M8.4, M9.3), infra.yml's apply as
# github-terraform. Without an environment: infra.yml's plan as github-planner (any ref, read-only).
OIDC_JOBS_IN_PRODUCTION = {
    ("deploy.yml", "deploy"),
    ("e2e.yml", "state"),
    ("e2e.yml", "e2e"),
    ("e2e.yml", "restore"),
    ("infra.yml", "apply"),
}
OIDC_JOBS_WITHOUT_ENVIRONMENT = {("infra.yml", "plan")}
# Jobs that call a reusable workflow whose job needs the token (they grant it, nothing else).
OIDC_CALLERS = {
    ("ci.yml", "infra"),
    ("deploy.yml", "ci"),
    ("deploy.yml", "infra-apply"),
    ("drift.yml", "drift"),
}


def test_only_the_expected_jobs_get_an_oidc_token() -> None:
    for name, job_name in OIDC_JOBS_IN_PRODUCTION | OIDC_JOBS_WITHOUT_ENVIRONMENT:
        job = WORKFLOWS[name]["jobs"][job_name]
        extra = {"actions": "read"} if (name, job_name) == ("e2e.yml", "state") else {}  # M16.4
        assert job["permissions"] == {"contents": "read", "id-token": "write", **extra}
        if (name, job_name) in OIDC_JOBS_IN_PRODUCTION:
            assert job["environment"] == "production"
        else:
            assert "environment" not in job
    for name, job_name in OIDC_CALLERS:
        job = WORKFLOWS[name]["jobs"][job_name]
        assert job["uses"].startswith("./.github/workflows/")
        assert job["permissions"] == {"contents": "read", "id-token": "write"}
    allowed = OIDC_JOBS_IN_PRODUCTION | OIDC_JOBS_WITHOUT_ENVIRONMENT | OIDC_CALLERS
    for name, workflow in WORKFLOWS.items():
        for job_name, other in workflow["jobs"].items():
            if (name, job_name) not in allowed:
                assert "id-token" not in other.get("permissions", {}), f"{name}: {job_name}"


def test_google_access_is_keyless_through_the_deploy_service_account(deploy: dict[str, Any]) -> None:
    env = deploy["env"]
    assert env["WIF_PROVIDER"] == (
        "projects/936912439652/locations/global/workloadIdentityPools/github/providers/github-actions"
    )
    assert env["DEPLOY_SA"] == "github-deployer@aviv-517610.iam.gserviceaccount.com"
    auth = _step(deploy["jobs"]["deploy"], "google-github-actions/auth@")["with"]
    assert auth["service_account"] == "${{ env.DEPLOY_SA }}"
    assert auth["workload_identity_provider"] == "${{ env.WIF_PROVIDER }}"
    assert auth["token_format"] == "access_token"
    assert "credentials_json" not in auth
    text = (WORKFLOWS_DIR / "deploy.yml").read_text(encoding="utf-8")
    assert "secrets." not in text and "ANTHROPIC" not in text


def test_the_image_is_ours_and_tagged_with_the_commit(deploy: dict[str, Any]) -> None:
    assert deploy["env"]["IMAGE_REPO"] == PRODUCTION["image"]["repository"]
    assert _step(deploy["jobs"]["deploy"], "Image name")["run"].splitlines() == [
        'echo "tag=${GITHUB_SHA::12}" >>"$GITHUB_OUTPUT"',
        'echo "ref=${IMAGE_REPO}:${GITHUB_SHA::12}" >>"$GITHUB_OUTPUT"',
    ]


def test_the_token_reaches_docker_login_through_stdin_only(deploy: dict[str, Any]) -> None:
    login = _step(deploy["jobs"]["deploy"], "Log in to Artifact Registry")
    assert login["env"] == {"ACCESS_TOKEN": "${{ steps.auth.outputs.access_token }}"}
    assert "--password-stdin" in login["run"] and "${{" not in login["run"]


def test_build_smoke_push_then_deploy_in_that_order(deploy: dict[str, Any]) -> None:
    runs = [s.get("run", "") for s in deploy["jobs"]["deploy"]["steps"]]
    order = [
        next(i for i, r in enumerate(runs) if r.startswith(prefix))
        for prefix in ("docker build --platform linux/amd64", "deploy/smoke-test.sh", "docker push", "helm upgrade", "deploy/workload.sh")
    ]
    assert order == sorted(order)
    assert order[-1] == len(runs) - 1 and runs[-1] == "deploy/workload.sh verify"
    assert not any("kubectl" in r for r in runs)


def test_the_deploy_applies_exactly_what_git_declares(deploy: dict[str, Any]) -> None:
    # 10-m16-plan.md decision 1. The whole command, so no flag is lost or added unnoticed.
    step = _step(deploy["jobs"]["deploy"], "Deploy the state declared in Git")
    assert step["env"] == {"TAG": "${{ steps.image.outputs.tag }}"}
    command = shlex.split(step["run"].replace("\\\n", ""))
    assert command == [
        *("helm", "upgrade", "--install", "avivops", "deploy/helm/avivops", "-n", "avivops", "--create-namespace"),
        *("-f", "deploy/helm/values-production.yaml", "--reset-values", "--set-string", "image.tag=$TAG"),
        *("--force-conflicts", "--rollback-on-failure", "--wait", "--timeout", "5m", "--description", "deploy $TAG"),
    ]
    known = set(re.findall(r"--[a-z][a-z-]+", _helm("upgrade", "--help").stdout))
    assert {flag for flag in command if flag.startswith("--")} <= known


def test_the_deploy_job_has_room_for_a_rollback_and_the_https_wait(deploy: dict[str, Any]) -> None:
    assert deploy["jobs"]["deploy"]["timeout-minutes"] >= 5 + 5 + 15 + 5


def test_gke_credentials_target_our_cluster(deploy: dict[str, Any]) -> None:
    gke = _step(deploy["jobs"]["deploy"], "google-github-actions/get-gke-credentials@")["with"]
    assert gke == {
        "cluster_name": "${{ env.CLUSTER }}",
        "location": "${{ env.REGION }}",
        "project_id": "${{ env.PROJECT_ID }}",
    }
    assert (deploy["env"]["CLUSTER"], deploy["env"]["REGION"], deploy["env"]["PROJECT_ID"]) == (
        "avivops",
        "us-central1",
        "aviv-517610",
    )


# ---------------------------------------------------------------------------
# e2e.yml (M9.4, docs/avivops/phase-1/13-m9-plan.md decisions 3, 5–8)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def e2e() -> dict[str, Any]:
    return WORKFLOWS["e2e.yml"]


def _runs(job: dict[str, Any]) -> list[str]:
    return [s.get("run", "") for s in job["steps"]]


def test_e2e_runs_after_a_deploy_on_main_and_on_demand_never_on_prs(e2e: dict[str, Any]) -> None:
    triggers = _triggers(e2e)
    assert set(triggers) == {"workflow_run", "workflow_dispatch"}  # no pull_request: no paid calls on PRs
    assert triggers["workflow_run"] == {"workflows": ["deploy"], "types": ["completed"], "branches": ["main"]}
    assert WORKFLOWS["deploy.yml"]["name"] == "deploy"
    assert e2e["jobs"]["state"]["if"] == (
        "github.event_name == 'workflow_dispatch' || github.event.workflow_run.conclusion == 'success'"
    )


def test_e2e_never_overlaps_a_deploy(e2e: dict[str, Any]) -> None:
    assert e2e["concurrency"] == WORKFLOWS["deploy.yml"]["concurrency"]


def test_e2e_targets_production_and_the_test_repository(e2e: dict[str, Any]) -> None:
    deploy_env = WORKFLOWS["deploy.yml"]["env"]
    for key in ("PROJECT_ID", "REGION", "CLUSTER", "WIF_PROVIDER", "DEPLOY_SA", "AVIVOPS_URL"):
        assert e2e["env"][key] == deploy_env[key], key
    assert e2e["env"]["E2E_APP_CLIENT_ID"] == PRODUCTION["githubAppClientId"]  # the App the service runs as
    assert e2e["env"]["E2E_REPO"] == "avivamidor1/avivops-sandbox"


def test_every_e2e_job_authenticates_keylessly_to_our_cluster(e2e: dict[str, Any]) -> None:
    for name, job in e2e["jobs"].items():
        uses = [s.get("uses", "").split("@")[0] for s in job["steps"] if "uses" in s]
        assert uses[0] == "actions/checkout", name
        auth, gke = uses.index("google-github-actions/auth"), uses.index("google-github-actions/get-gke-credentials")
        assert auth + 1 == gke, name
        auth = _step(job, "google-github-actions/auth@")["with"]
        assert auth == {
            "project_id": "${{ env.PROJECT_ID }}",
            "workload_identity_provider": "${{ env.WIF_PROVIDER }}",
            "service_account": "${{ env.DEPLOY_SA }}",
        }, name
        assert not any("kubectl" in r or "gcloud" in r for r in _runs(job)), name  # only through the scripts


def _state_step(e2e: dict[str, Any], tmp_path: Path, step: str, fakes: dict[str, str], **env: str) -> tuple[int, str, str]:
    """Run one step of the state job for real, with fake commands; (exit code, GITHUB_OUTPUT, calls)."""
    for name, body in fakes.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f'#!/usr/bin/env bash\necho "$*" >>"$LOG"\n{body}\n')
        path.chmod(0o755)
    for name in ("log", "out", "summary"):
        (tmp_path / name).write_text("")
    done = subprocess.run(
        ["bash", "-e", "-c", _step(e2e["jobs"]["state"], step)["run"]],
        cwd=tmp_path,
        env={
            "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "LOG": str(tmp_path / "log"),
            "GITHUB_OUTPUT": str(tmp_path / "out"),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
            "GITHUB_REPOSITORY": "o/r",
            **env,
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    return done.returncode, (tmp_path / "out").read_text(), (tmp_path / "log").read_text()


@pytest.mark.parametrize(
    ("conclusion", "code", "out"),
    [("success", 0, "deployed=true\n"), ("skipped", 0, ""), ("failure", 1, ""), ("", 1, "")],
)
def test_the_e2e_is_skipped_only_when_the_run_deployed_nothing(
    e2e: dict[str, Any], tmp_path: Path, conclusion: str, code: int, out: str
) -> None:
    result = _state_step(
        e2e, tmp_path, "Was anything deployed?", {"bin/gh": f"printf '%s' '{conclusion}'"}, EVENT="workflow_run", RUN_ID="42"
    )
    assert result[:2] == (code, out)
    assert "repos/o/r/actions/runs/42/jobs?per_page=100" in result[2]
    assert 'select(.name == "deploy") | .conclusion' in result[2]
    assert "deploy" in WORKFLOWS["deploy.yml"]["jobs"] and WORKFLOWS["deploy.yml"]["jobs"]["deploy"]["name"] == "deploy"


def test_an_api_error_fails_and_a_manual_e2e_always_runs(e2e: dict[str, Any], tmp_path: Path) -> None:
    broken = {"bin/gh": "exit 1"}
    assert _state_step(e2e, tmp_path, "Was anything", broken, EVENT="workflow_run", RUN_ID="42")[:2] == (1, "")
    assert _state_step(e2e, tmp_path, "Was anything", broken, EVENT="workflow_dispatch", RUN_ID="") == (0, "deployed=true\n", "")


@pytest.mark.parametrize(
    ("declared", "cluster", "code"),
    [("paused", "paused", 0), ("live", "live", 0), ("paused", "live", 1), ("live", "paused", 1), ("paused", "break", 1)],
)
def test_the_state_is_what_git_declares_and_the_cluster_must_match(
    e2e: dict[str, Any], tmp_path: Path, declared: str, cluster: str, code: int
) -> None:
    fake = {"deploy/workload.sh": f'case "$1" in declared) echo {declared} ;; status) echo {cluster} ;; esac'}
    result = _state_step(e2e, tmp_path, "Read the declared state", fake)
    assert result == (code, "" if code else f"state={declared}\n", "declared\nstatus\n")  # reads, nothing else


def test_an_unreadable_declaration_stops_the_e2e(e2e: dict[str, Any], tmp_path: Path) -> None:
    code, out, _ = _state_step(e2e, tmp_path, "Read the declared state", {"deploy/workload.sh": "exit 1"})
    assert code != 0 and out == ""


def test_nothing_deployed_skips_every_later_step_and_job(e2e: dict[str, Any]) -> None:
    job = e2e["jobs"]["state"]
    assert job["outputs"] == {"state": "${{ steps.read.outputs.state }}"}
    first, *later = job["steps"]
    assert first["name"] == "Was anything deployed?" and "if" not in first
    assert later and all(s["if"] == "steps.deployed.outputs.deployed == 'true'" for s in later)
    assert e2e["jobs"]["e2e"]["if"] == "needs.state.outputs.state != ''"  # restore: only from 'paused'


def test_every_e2e_job_uses_the_deployed_commit(e2e: dict[str, Any]) -> None:
    # On workflow_run a plain checkout takes main's newest commit, not the one deployed.
    for name, job in e2e["jobs"].items():
        ref = _step(job, "actions/checkout@")["with"]["ref"]
        assert ref == "${{ github.event.workflow_run.head_sha || github.sha }}", name


def test_a_failed_helm_download_cannot_stop_the_pause(e2e: dict[str, Any]) -> None:
    # workload.sh then pauses with kubectl; before the resume the same failure must stop the job.
    assert _step(e2e["jobs"]["restore"], "azure/setup-helm@")["continue-on-error"] is True
    assert "continue-on-error" not in _step(e2e["jobs"]["e2e"], "azure/setup-helm@")


def test_the_e2e_job_resumes_only_from_paused_then_runs_the_runner(e2e: dict[str, Any]) -> None:
    job = e2e["jobs"]["e2e"]
    assert job["needs"] == "state"
    resume = _step(job, "Resume")
    assert resume["if"] == "needs.state.outputs.state == 'paused'"
    assert resume["run"] == "deploy/workload.sh resume"  # never --dry-run
    runs = _runs(job)
    assert "uv sync --frozen --no-dev" in runs
    assert runs.index("deploy/workload.sh resume") < runs.index("uv run --no-sync python tests/e2e/run_e2e.py")
    assert _step(job, "astral-sh/setup-uv@")["with"]["version"] == (
        _step(WORKFLOWS["ci.yml"]["jobs"]["lint-test"], "astral-sh/setup-uv@")["with"]["version"]
    )


def test_the_token_is_read_only_by_the_e2e_step_through_env(e2e: dict[str, Any]) -> None:
    text = (WORKFLOWS_DIR / "e2e.yml").read_text(encoding="utf-8")
    assert text.count("secrets.") == 2  # the free token check and the E2E, both in the e2e job
    for prefix, run in (
        ("Token check", "uv run --no-sync python tests/e2e/run_e2e.py --check-token"),
        ("E2E against production", "uv run --no-sync python tests/e2e/run_e2e.py"),
    ):
        step = _step(e2e["jobs"]["e2e"], prefix)
        assert step["env"] == {"E2E_GITHUB_TOKEN": "${{ secrets.E2E_GITHUB_TOKEN }}"}
        assert step["run"] == run
    for name in WORKFLOWS:
        if name != "e2e.yml":
            assert "E2E_GITHUB_TOKEN" not in (WORKFLOWS_DIR / name).read_text(encoding="utf-8"), name


def test_everything_that_can_fail_for_free_runs_before_the_resume(e2e: dict[str, Any]) -> None:
    """M9.7b: a broken install, or a missing or expired token, must fail before the LB bills."""
    steps = e2e["jobs"]["e2e"]["steps"]
    names = [s.get("name") or s["uses"].split("@")[0] for s in steps]
    resume = names.index("Resume (it was paused)")
    for before in ("astral-sh/setup-uv", "azure/setup-helm", "Install (locked, runtime only)", "Token check (free)"):
        assert names.index(before) < resume, before
    assert names[-1] == "E2E against production (paid)"


def test_the_e2e_job_has_room_for_the_whole_wait(e2e: dict[str, Any]) -> None:
    # rollout 5 (+ 5 for a rollback, which then ends the job) + stable-HTTPS wait 15 + two reviews 2 x 5 + setup: under the job's limit.
    assert e2e["jobs"]["e2e"]["timeout-minutes"] >= 5 + 15 + 10 + 5


def test_restore_always_pauses_what_was_paused(e2e: dict[str, Any]) -> None:
    job = e2e["jobs"]["restore"]
    assert job["needs"] == ["state", "e2e"]
    assert job["if"] == (
        "always() && needs.state.result == 'success' && needs.state.outputs.state == 'paused'"
    )
    run = _step(job, "Pause again")["run"]
    lines = [line.strip() for line in run.splitlines()]
    assert lines[0] == "deploy/workload.sh pause"
    assert lines[1] == "state=$(deploy/workload.sh status)"  # read back, not assumed
    assert lines[2].startswith('[ "$state" = paused ] || {') and "exit 1" in lines[2]


def test_ci_still_never_runs_the_e2e() -> None:
    text = (WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8")
    assert "run_e2e" not in text and "workload.sh" not in text
