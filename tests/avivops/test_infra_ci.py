"""AvivOps M14.1: the scripts CI uses around Terraform. Offline.

docs/avivops/phase-2/08-m14-plan.md decision 4: infra/check_plan.py refuses any plan that
deletes, replaces or forgets a resource (prevent_destroy doesn't cover a removed block), and its
summary shows addresses and actions only, never values.
Decision 2: infra/changed.sh is the one list of what counts as an infrastructure change
(infra/**, the alert JSON files that monitoring.tf reads, and infra.yml itself).
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CHECK_PLAN = ROOT / "infra" / "check_plan.py"
CHANGED = ROOT / "infra" / "changed.sh"

_spec = importlib.util.spec_from_file_location("check_plan", CHECK_PLAN)
assert _spec and _spec.loader
check_plan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_plan)


def _change(address: str, *actions: str, importing: bool = False) -> dict[str, Any]:
    change: dict[str, Any] = {"actions": list(actions), "before": {"secret": "s3cr3t"}, "after": {"secret": "s3cr3t"}}
    if importing:
        change["importing"] = {"id": "projects/p/x"}
    return {"address": address, "mode": "managed", "change": change}


def _plan(*changes: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"format_version": "1.2", "resource_changes": list(changes), **extra}


# --- check_plan.py -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "actions",
    [("no-op",), ("read",), ("create",), ("update",)],
)
def test_allowed_actions_pass(actions: tuple[str, ...]) -> None:
    refusals, _ = check_plan.check(_plan(_change("google_compute_global_address.avivops", *actions)))
    assert refusals == []


@pytest.mark.parametrize(
    ("actions", "label"),
    [
        (("delete",), "delete"),  # e.g. a resource block removed from the code
        (("delete", "create"), "replace"),
        (("create", "delete"), "replace"),  # create_before_destroy
        (("forget",), "forget"),  # a removed block with destroy = false
        (("create", "forget"), "create+forget"),
    ],
)
def test_delete_replace_and_forget_are_refused(actions: tuple[str, ...], label: str) -> None:
    plan = _plan(
        _change('google_project_service.apis["dns.googleapis.com"]', "no-op"),
        _change("google_container_cluster.avivops", *actions),
    )
    refusals, summary = check_plan.check(plan)
    assert refusals == [f"google_container_cluster.avivops: {label}"]
    assert "**Refused" in summary


def test_an_errored_plan_is_refused() -> None:
    refusals, _ = check_plan.check(_plan(errored=True))
    assert refusals == ["the plan errored"]


def test_an_empty_plan_says_no_changes() -> None:
    refusals, summary = check_plan.check(_plan(_change("google_dns_record_set.api", "no-op")))
    assert refusals == []
    assert "**No changes.**" in summary
    assert "google_dns_record_set.api" not in summary  # no-ops are only counted


def test_the_summary_lists_changes_imports_and_drift_but_never_values() -> None:
    plan = _plan(
        _change('google_monitoring_alert_policy.avivops["left-running"]', "update"),
        _change("google_artifact_registry_repository.avivops", "no-op", importing=True),
        resource_drift=[{"address": "google_container_cluster.avivops", "change": {"actions": ["update"]}}],
    )
    refusals, summary = check_plan.check(plan)
    assert refusals == []
    assert '| `google_monitoring_alert_policy.avivops["left-running"]` | update |' in summary
    assert "| `google_artifact_registry_repository.avivops` | no-op (importing) |" in summary
    assert "- `google_container_cluster.avivops`" in summary
    assert "s3cr3t" not in summary and "projects/p/x" not in summary


def _run_check_plan(plan: dict[str, Any], tmp_path: Path) -> tuple[int, str, str]:
    summary = tmp_path / "summary.md"
    env = {**os.environ, "GITHUB_STEP_SUMMARY": str(summary)}
    result = subprocess.run(
        [sys.executable, str(CHECK_PLAN)], input=json.dumps(plan), capture_output=True, text=True, env=env
    )
    return result.returncode, result.stdout, summary.read_text(encoding="utf-8")


def test_the_script_exits_nonzero_and_annotates_a_refusal(tmp_path: Path) -> None:
    code, out, summary = _run_check_plan(
        _plan(_change('google_secret_manager_secret.avivops["a"]', "delete")), tmp_path
    )
    assert code == 1
    assert '::error::refused: google_secret_manager_secret.avivops["a"]: delete' in out
    assert "**Refused" in summary


def test_the_script_passes_a_clean_plan(tmp_path: Path) -> None:
    code, _, summary = _run_check_plan(_plan(_change("google_dns_record_set.api", "update")), tmp_path)
    assert code == 0
    assert "update: 1" in summary


def test_check_plan_needs_only_the_standard_library() -> None:
    text = CHECK_PLAN.read_text(encoding="utf-8")
    imports = {line.split()[1].split(".")[0] for line in text.splitlines() if line.startswith(("import ", "from "))}
    assert imports <= {"__future__", "json", "os", "sys", "collections", "typing"}


# --- changed.sh ----------------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "README.md").write_text("x\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def _commit(repo: Path, path: str) -> tuple[str, str]:
    """Commit one new file at `path`; return (base, head)."""
    base = _git(repo, "rev-parse", "HEAD")
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("change\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", path)
    return base, _git(repo, "rev-parse", "HEAD")


def _changed(repo: Path, base: str, head: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(CHANGED), base, head], cwd=repo, capture_output=True, text=True)


@pytest.mark.parametrize(
    "path",
    [
        "infra/production/registry.tf",
        "infra/bootstrap/iam.tf",
        "deploy/monitoring/alert-left-running.json",
        ".github/workflows/infra.yml",
    ],
)
def test_infrastructure_paths_count_as_changed(repo: Path, path: str) -> None:
    result = _changed(repo, *_commit(repo, path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert path in result.stdout


@pytest.mark.parametrize(
    "path",
    ["src/avivops/app.py", "deploy/helm/avivops/templates/deployment.yaml", "docs/infra/notes.md", ".github/workflows/infra.yml.bak"],
)
def test_other_paths_do_not(repo: Path, path: str) -> None:
    result = _changed(repo, *_commit(repo, path))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "infra changed: no" in result.stdout


@pytest.mark.parametrize("base", ["", "0000000000000000000000000000000000000000"])
def test_no_base_counts_as_changed(repo: Path, base: str) -> None:
    assert _changed(repo, base, "HEAD").returncode == 0


def test_a_bad_revision_is_an_error_not_a_no(repo: Path) -> None:
    assert _changed(repo, "deadbeef", "HEAD").returncode == 2


def test_changed_sh_is_executable_and_strict() -> None:
    assert os.access(CHANGED, os.X_OK)
    text = CHANGED.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text


# --- infra.yml (08-m14-plan.md decisions 1, 3, 6, 7) ---------------------------------------------

WORKFLOWS_DIR = ROOT / ".github" / "workflows"
INFRA_YML = WORKFLOWS_DIR / "infra.yml"
PRODUCTION = ROOT / "infra" / "production"
BOOTSTRAP = ROOT / "infra" / "bootstrap"
POOLS = "projects/936912439652/locations/global/workloadIdentityPools"


@pytest.fixture(scope="module")
def infra() -> dict[str, Any]:
    return yaml.safe_load(INFRA_YML.read_text(encoding="utf-8"))


def _named(job: dict[str, Any], prefix: str) -> dict[str, Any]:
    matches = [s for s in job["steps"] if s.get("name", "").startswith(prefix) or s.get("uses", "").startswith(prefix)]
    assert len(matches) == 1, f"one step starting with {prefix!r}"
    return matches[0]


def _index(job: dict[str, Any], prefix: str) -> int:
    return job["steps"].index(_named(job, prefix))


def _runs(job: dict[str, Any]) -> str:
    return "\n".join(step.get("run", "") for step in job["steps"])


def _terraform_commands(text: str, sub: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if re.search(rf"terraform\b.*\s{sub}(\s|$)", line)]


def test_infra_is_reusable_only_with_a_mode_and_a_drift_switch(infra: dict[str, Any]) -> None:
    triggers = infra.get("on", infra.get(True))
    assert set(triggers) == {"workflow_call"}
    inputs = triggers["workflow_call"]["inputs"]
    assert inputs["mode"]["type"] == "string" and inputs["mode"]["required"] is True
    assert inputs["drift"] == {**inputs["drift"], "type": "boolean", "default": False}
    assert infra["defaults"] == {"run": {"shell": "bash"}}  # -eo pipefail: a failed show isn't masked


def test_a_mistyped_mode_fails_instead_of_skipping_both_jobs(infra: dict[str, Any]) -> None:
    plan, apply = infra["jobs"]["plan"], infra["jobs"]["apply"]
    assert plan["if"] == "inputs.mode != 'apply'"
    assert apply["if"] == "inputs.mode == 'apply'"
    assert _index(plan, "Mode") == 0
    assert '[ "$MODE" = plan ] ||' in _named(plan, "Mode")["run"]


def test_each_job_uses_its_own_identity(infra: dict[str, Any]) -> None:
    env = infra["env"]
    assert env["PLANNER_PROVIDER"] == f"{POOLS}/github-planner/providers/github-planner"
    assert env["PLANNER_SA"] == "github-planner@aviv-517610.iam.gserviceaccount.com"
    assert env["TERRAFORM_PROVIDER"] == f"{POOLS}/github-terraform/providers/github-terraform"
    assert env["TERRAFORM_SA"] == "github-terraform@aviv-517610.iam.gserviceaccount.com"
    wif = (BOOTSTRAP / "wif.tf").read_text(encoding="utf-8")
    iam = (BOOTSTRAP / "iam.tf").read_text(encoding="utf-8")
    for name in ("github-planner", "github-terraform"):
        assert f'workload_identity_pool_id = "{name}"' in wif
        assert f'workload_identity_pool_provider_id = "{name}"' in wif
        assert f'account_id   = "{name}"' in iam
    plan_auth = _named(infra["jobs"]["plan"], "google-github-actions/auth@")["with"]
    apply_auth = _named(infra["jobs"]["apply"], "google-github-actions/auth@")["with"]
    assert plan_auth["workload_identity_provider"] == "${{ env.PLANNER_PROVIDER }}"
    assert plan_auth["service_account"] == "${{ env.PLANNER_SA }}"
    assert apply_auth["workload_identity_provider"] == "${{ env.TERRAFORM_PROVIDER }}"
    assert apply_auth["service_account"] == "${{ env.TERRAFORM_SA }}"
    for auth in (plan_auth, apply_auth):
        assert "credentials_json" not in auth
    # The WIF conditions: github-terraform only in production, the planner without an environment.
    assert infra["jobs"]["apply"]["environment"] == "production"
    assert "environment" not in infra["jobs"]["plan"]


def test_the_plan_job_never_locks_state_and_never_applies(infra: dict[str, Any]) -> None:
    text = _runs(infra["jobs"]["plan"])
    plans = _terraform_commands(text, "plan")
    assert plans and all("-lock=false" in command for command in plans)
    assert _terraform_commands(text, "apply") == []
    assert "-lock=false" not in _runs(infra["jobs"]["apply"])


def test_the_apply_job_applies_only_the_saved_plan_after_the_guard(infra: dict[str, Any]) -> None:
    job = infra["jobs"]["apply"]
    applies = _terraform_commands(_runs(job), "apply")
    assert applies == ["terraform -chdir=infra/production apply -lock-timeout=120s tfplan"]
    assert "-auto-approve" not in INFRA_YML.read_text(encoding="utf-8")
    apply_step = _named(job, "Apply the saved plan")
    assert apply_step["if"] == "steps.plan.outputs.changes == 'true'"  # no changes, no apply
    assert "-out=tfplan" in _named(job, "Plan production")["run"]
    assert _index(job, "Plan production") < _index(job, "Guard") < _index(job, "Apply the saved plan")
    assert "guard" not in apply_step.get("if", "") and "if" not in _named(job, "Guard")


def test_every_plan_goes_through_the_guard(infra: dict[str, Any]) -> None:
    for job in infra["jobs"].values():
        guard = _named(job, "Guard")
        assert guard["run"] == "terraform -chdir=infra/production show -json tfplan | python3 infra/check_plan.py"
    # show -json goes only into the guard, never to the log.
    shows = [line for line in INFRA_YML.read_text(encoding="utf-8").splitlines() if "show -json" in line]
    assert all("| python3 infra/check_plan.py" in line for line in shows)


def test_every_init_uses_the_committed_lock_file(infra: dict[str, Any]) -> None:
    inits = _terraform_commands(INFRA_YML.read_text(encoding="utf-8"), "init")
    assert len(inits) == 3  # validate (loop over both roots), plan, apply
    assert all("-lockfile=readonly" in command for command in inits)


def test_terraform_matches_both_roots_and_its_wrapper_is_off(infra: dict[str, Any]) -> None:
    for job in infra["jobs"].values():
        setup = _named(job, "hashicorp/setup-terraform@")["with"]
        assert setup["terraform_wrapper"] is False
        for root in (BOOTSTRAP, PRODUCTION):
            required = re.search(
                r'required_version\s*=\s*"([^"]+)"', (root / "versions.tf").read_text(encoding="utf-8")
            )
            assert required and setup["terraform_version"] == required.group(1)


def test_format_always_validate_both_roots_and_plan_only_when_changed(infra: dict[str, Any]) -> None:
    job = infra["jobs"]["plan"]
    assert "if" not in _named(job, "Format")
    assert _named(job, "Format")["run"] == "terraform fmt -check -recursive -diff infra"
    validate = _named(job, "Validate")
    assert validate["if"] == "steps.changed.outputs.validate == 'true'"
    assert "for root in bootstrap production" in validate["run"]
    for prefix in ("google-github-actions/auth@", "The planner can't write", "Plan production", "Guard"):
        assert _named(job, prefix)["if"] == "steps.changed.outputs.plan == 'true'"
    changed = _named(job, "Infrastructure changed?")["run"]
    assert 'infra/changed.sh "$BASE" HEAD' in changed
    assert "*) exit 1" in changed  # a git error (exit 2) fails, never reads as "no change"


def test_only_dependabot_or_fork_prs_may_skip_the_plan_for_lack_of_a_token(infra: dict[str, Any]) -> None:
    step = _named(infra["jobs"]["plan"], "Infrastructure changed?")
    assert step["env"]["PR_AUTHOR"] == "${{ github.event.pull_request.user.login }}"
    run = step["run"]
    assert 'echo "OIDC token available: $oidc"' in run
    assert "$ACTIONS_ID_TOKEN_REQUEST_URL" not in run.replace("${ACTIONS_ID_TOKEN_REQUEST_URL:-}", "")
    assert '[ "$PR_AUTHOR" = "dependabot[bot]" ]' in run
    assert '[ "$HEAD_REPO" != "$GITHUB_REPOSITORY" ]' in run
    assert 'echo "::error::no OIDC token; the plan can\'t run"' in run


def test_the_planner_proves_it_cannot_write_or_read_secret_values(infra: dict[str, Any]) -> None:
    job = infra["jobs"]["plan"]
    proof = _named(job, "The planner can't write")
    assert proof["env"] == {"ACCESS_TOKEN": "${{ steps.auth.outputs.access_token }}"}
    assert _named(job, "google-github-actions/auth@")["with"]["token_format"] == "access_token"
    run = proof["run"]
    secrets_tf = (PRODUCTION / "secrets.tf").read_text(encoding="utf-8")
    names = re.findall(r'^\s+"([a-z-]+)",$', secrets_tf.split("toset([", 1)[1].split("])", 1)[0], re.M)
    assert len(names) == 3
    assert f"for secret in {' '.join(names)}; do" in run
    assert '"secretmanager.versions.access"' in run
    assert "cloudresourcemanager.googleapis.com/v3/projects/$PROJECT_ID:testIamPermissions" in run
    assert "iam/testPermissions?permissions=storage.objects.create&permissions=storage.objects.delete" in run
    assert 'exit "$fail"' in run
    assert (
        _index(job, "google-github-actions/auth@")
        < _index(job, "The planner can't write")
        < _index(job, "Plan production")
    )


HELD = {"permissions": ["secretmanager.secrets.get"]}


@pytest.mark.parametrize(
    ("secret", "project", "bucket", "ok"),
    [
        (HELD, {}, {}, True),
        ({}, {}, {}, False),  # an unknown secret answers with an empty list: not a proof
        ({"permissions": [*HELD["permissions"], "secretmanager.versions.access"]}, {}, {}, False),
        (HELD, {"permissions": ["container.clusters.update"]}, {}, False),
        (HELD, {}, {"permissions": ["storage.objects.create"]}, False),
    ],
)
def test_the_proof_step_accepts_only_the_expected_permissions(
    infra: dict[str, Any], tmp_path: Path, secret: Any, project: Any, bucket: Any, ok: bool
) -> None:
    # The step's own script, with a fake curl that answers by URL.
    curl = tmp_path / "curl"
    curl.write_text(
        '#!/usr/bin/env bash\ncase "${!#}" in\n'
        f"*secretmanager*) echo '{json.dumps(secret)}' ;;\n"
        f"*cloudresourcemanager*) echo '{json.dumps(project)}' ;;\n"
        f"*storage*) echo '{json.dumps(bucket)}' ;;\n*) exit 22 ;;\nesac\n"
    )
    curl.chmod(0o755)
    env = {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "ACCESS_TOKEN": "fake-token",
        **{key: infra["env"][key] for key in ("PROJECT_ID", "STATE_BUCKET")},
    }
    run = _named(infra["jobs"]["plan"], "The planner can't write")["run"]
    result = subprocess.run(["bash", "-eo", "pipefail", "-c", run], env=env, capture_output=True, text=True)
    assert (result.returncode == 0) is ok, result.stdout + result.stderr
    assert ("::error::" in result.stdout) is not ok
    assert "fake-token" not in result.stdout + result.stderr


def test_a_drift_run_fails_on_any_planned_change(infra: dict[str, Any]) -> None:
    verdict = _named(infra["jobs"]["plan"], "Drift verdict")
    assert verdict["if"] == "inputs.drift && steps.plan.outputs.changes == 'true'"
    assert "exit 1" in verdict["run"]
    assert 'if [ "$DRIFT" = true ]' in _named(infra["jobs"]["plan"], "Infrastructure changed?")["run"]


def test_nothing_leaks_into_public_logs_or_artifacts() -> None:
    text = INFRA_YML.read_text(encoding="utf-8")
    for word in ("upload-artifact", "terraform output", "TF_LOG", "${{ secrets.", "set -x"):
        assert word not in text


def test_every_run_block_is_valid_bash_without_inline_expressions(infra: dict[str, Any]) -> None:
    # No actionlint/shellcheck here; at least the syntax. Values reach scripts through env only.
    for job_name, job in infra["jobs"].items():
        for step in job["steps"]:
            if "run" in step:
                assert "${{" not in step["run"], f"{job_name}: {step.get('name')}"
                result = subprocess.run(["bash", "-n"], input=step["run"], capture_output=True, text=True)
                assert result.returncode == 0, f"{job_name}: {step.get('name')}: {result.stderr}"


# --- drift.yml (08-m14-plan.md decision 5) -------------------------------------------------------


def test_drift_is_weekly_or_manual_read_only_and_never_applies() -> None:
    drift = yaml.safe_load((WORKFLOWS_DIR / "drift.yml").read_text(encoding="utf-8"))
    triggers = drift.get("on", drift.get(True))
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert len(triggers["schedule"]) == 1
    minute, hour, day, month, weekday = triggers["schedule"][0]["cron"].split()
    assert minute.isdigit() and hour.isdigit() and weekday.isdigit()  # once a week
    assert (day, month) == ("*", "*")
    assert set(drift["jobs"]) == {"drift"}
    job = drift["jobs"]["drift"]
    assert job["uses"] == "./.github/workflows/infra.yml"
    assert job["with"] == {"mode": "plan", "drift": True}


def test_only_the_deploy_applies_infrastructure() -> None:
    applying = set()
    for path in WORKFLOWS_DIR.glob("*.yml"):
        for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items():
            if job.get("uses") == "./.github/workflows/infra.yml" and job["with"]["mode"] != "plan":
                applying.add((path.name, name))
    assert applying == {("deploy.yml", "infra-apply")}
