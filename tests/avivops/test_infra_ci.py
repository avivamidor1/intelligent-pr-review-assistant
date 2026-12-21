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
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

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
    ["src/avivops/app.py", "deploy/k8s/30-deployment.yaml", "docs/infra/notes.md", ".github/workflows/infra.yml.bak"],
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
