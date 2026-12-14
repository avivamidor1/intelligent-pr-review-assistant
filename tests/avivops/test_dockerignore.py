"""AvivOps M5.2: the image build context is an allowlist that never includes secrets. Offline:
reads `.dockerignore` only (Docker applies the last matching line, so order is checked)."""

from __future__ import annotations

from pathlib import Path

DOCKERIGNORE = Path(__file__).resolve().parents[2] / ".dockerignore"

ALLOWED = {"pyproject.toml", "uv.lock", "README.md", "src/"}
MUST_EXCLUDE = {".env", ".env.*", "**/*.pem", "langfuse/", ".venv", ".git", "**/__pycache__"}


def _patterns() -> list[str]:
    lines = DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def test_starts_by_ignoring_everything() -> None:
    assert _patterns()[0] == "*"


def test_reincludes_only_the_build_inputs() -> None:
    reincluded = {p[1:] for p in _patterns() if p.startswith("!")}
    assert reincluded == ALLOWED


def test_secret_and_local_paths_are_excluded_after_the_reincludes() -> None:
    patterns = _patterns()
    last_reinclude = max(i for i, p in enumerate(patterns) if p.startswith("!"))
    after = set(patterns[last_reinclude + 1 :])
    missing = MUST_EXCLUDE - after
    assert not missing, f"must be excluded after the re-includes: {sorted(missing)}"
