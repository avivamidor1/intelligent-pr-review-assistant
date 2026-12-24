"""AvivOps M16.3: deploy/changed.sh, the one list of what a deploy delivers. Offline.

docs/avivops/phase-2/10-m16-plan.md decision 7: the image's inputs, the chart, its values, the
deploy scripts and deploy.yml. Not Terraform's alert JSON, not the docs.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from test_infra_ci import _commit, _git, repo  # noqa: F401 (repo is a fixture)

ROOT = Path(__file__).resolve().parents[2]
CHANGED = ROOT / "deploy" / "changed.sh"


def _changed(cwd: Path, base: str, head: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(CHANGED), base, head], cwd=cwd, capture_output=True, text=True)


@pytest.mark.parametrize(
    "path",
    [
        "src/avivops/app.py",
        "src/agent_workflow/project_context.md",  # part of the image, although it is Markdown
        "pyproject.toml",
        "uv.lock",
        "Dockerfile",
        ".dockerignore",
        "deploy/helm/values-production.yaml",
        "deploy/helm/avivops/templates/deployment.yaml",
        "deploy/workload.sh",
        ".github/workflows/deploy.yml",
    ],
)
def test_app_and_chart_paths_count_as_changed(repo: Path, path: str) -> None:  # noqa: F811
    result = _changed(repo, *_commit(repo, path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app changed: yes" in result.stdout and path in result.stdout


@pytest.mark.parametrize(
    "path",
    [
        "infra/production/registry.tf",
        "deploy/monitoring/alert-left-running.json",
        "deploy/helm/avivops/README.md",
        "docs/src/notes.md",
        "tests/avivops/test_app.py",
        "docs/pyproject.toml",
        "uv.lock.bak",
        ".github/workflows/ci.yml",
        ".github/workflows/infra.yml",
    ],
)
def test_other_paths_do_not(repo: Path, path: str) -> None:  # noqa: F811
    result = _changed(repo, *_commit(repo, path))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "app changed: no" in result.stdout


def test_an_app_change_behind_an_infrastructure_change_still_counts(repo: Path) -> None:  # noqa: F811
    # The reason for the last *successful* run as the base: a failed deploy, then an infra merge.
    base, _ = _commit(repo, "src/avivops/app.py")
    _, head = _commit(repo, "infra/production/registry.tf")
    assert _changed(repo, base, head).returncode == 0


def test_a_deleted_file_counts(repo: Path) -> None:  # noqa: F811
    _, base = _commit(repo, "src/avivops/old.py")
    _git(repo, "rm", "-q", "src/avivops/old.py")
    _git(repo, "commit", "-q", "-m", "delete")
    assert _changed(repo, base, "HEAD").returncode == 0


@pytest.mark.parametrize("base", ["", "0000000000000000000000000000000000000000"])
def test_no_base_counts_as_changed(repo: Path, base: str) -> None:  # noqa: F811
    assert _changed(repo, base, "HEAD").returncode == 0


def test_an_error_is_not_a_no(repo: Path) -> None:  # noqa: F811
    assert _changed(repo, "deadbeef", "HEAD").returncode == 2
    assert _changed(repo, "HEAD", "").returncode == 2


def test_changed_sh_is_executable_and_strict() -> None:
    assert os.access(CHANGED, os.X_OK)
    text = CHANGED.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n") and "set -euo pipefail" in text
