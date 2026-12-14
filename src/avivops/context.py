"""Repository context for a review, assembled from the repository's own files (D6, Option B).

Design: docs/avivops/phase-1/05-m1-plan.md, Part 1. Pure functions: the service fetches the
files (from the PR's **base** branch, so a PR can't change the context of its own review) and
passes their text here. Nothing in this module does I/O except reading the engine's bundled
generic default.

Layers, in priority order (also the order of the sections, and of the size budget):
1. `.avivops/context.md`, if present: the repository's own context in the engine's format
   (core paths + conventions), used as written. It's the only source of core paths. When it
   exists, the instruction file, contributing guide and README are not used.
2. Otherwise: the first instruction file for AI assistants, then the contributing guide.
3. Always, when present: one dependency manifest, then the top two levels of the file tree.
4. Otherwise last: the README, the weakest source for review purposes.
When none of the convention sources (1, 2, the README) exists, the engine's generic default
context takes their place.

Every embedded file is untrusted text (the engine escapes our block tags and tells the model
it's data, M1.1). Here, the headings of every file except `.avivops/context.md` are moved two
levels down (`#` → `###`), so only this module's `##` lines start sections. That keeps the
engine's `read_project_context` topics one per source, and stops a README from defining
core paths with a `## Core paths` heading of its own.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from agent_workflow import config as engine_config
from agent_workflow.preprocessing import load_core_patterns

# ---------------------------------------------------------------------------
# Sources, in priority order within each group. Lookups ignore case.
# ---------------------------------------------------------------------------

AVIVOPS_CONTEXT_FILE = ".avivops/context.md"
INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md", ".github/copilot-instructions.md", ".cursorrules")
CONTRIBUTING_FILES = ("CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md")
README_FILES = ("README.md", "README.rst", "README.txt", "README")
# Manifests say what the project is built with. Lockfiles are never read: they're large and
# say nothing a reviewer needs.
MANIFEST_FILES = (
    "pyproject.toml", "package.json", "go.mod", "Cargo.toml", "pom.xml", "build.gradle.kts",
    "build.gradle", "Gemfile", "composer.json", "setup.py", "requirements.txt",
)

# ---------------------------------------------------------------------------
# Size budgets, in characters. INITIAL VALUES, not measured on real reviews (M1.6 was
# skipped). The total ≈ 6K tokens: enough for a page of conventions per source, small next
# to a PR, and the architecture prompt caches it across one repository's reviews.
# ---------------------------------------------------------------------------

TOTAL_MAX_CHARS = 24_000
AVIVOPS_CONTEXT_MAX_CHARS = 12_000  # the repository's own, written for review: more room
SOURCE_MAX_CHARS = 6_000  # each other file
TREE_MAX_CHARS = 2_000
# A source cut to fewer characters than this by the total budget is left out instead: a
# few hundred characters of a README say nothing useful.
MIN_SECTION_CHARS = 400

_MARKER_ROOM = 40  # room kept for the "… [N more characters]" marker


@dataclass(frozen=True)
class ContextSource:
    """One file (or the file tree) the context was built from."""

    label: str
    truncated: bool = False


@dataclass(frozen=True)
class RepoContext:
    """The engine's `project_context` input, and where it came from."""

    markdown: str
    sources: tuple[ContextSource, ...]
    omitted: tuple[str, ...]  # found, but left out by the total budget
    used_default: bool  # the engine's generic default stands in for the conventions
    core_paths_defined: bool

    def provenance(self) -> str:
        """One line for the trace and the PR comment, e.g. "Context: AGENTS.md, pyproject.toml
        (truncated), file tree. No core paths are defined; …"."""
        parts = [f"{s.label} (truncated)" if s.truncated else s.label for s in self.sources]
        if self.used_default:
            parts.insert(0, "generic defaults (none of the files AvivOps reads describes the repository)")
        line = f"Context: {', '.join(parts)}."
        if self.omitted:
            line += f" Left out over the size budget: {', '.join(self.omitted)}."
        if not self.core_paths_defined:
            line += f" No core paths are defined; add `{AVIVOPS_CONTEXT_FILE}` to define them."
        return line


# ---------------------------------------------------------------------------
# Which files to fetch
# ---------------------------------------------------------------------------


def files_to_fetch(tree_paths: Iterable[str]) -> list[str]:
    """The files the context will use, as spelled in the repository, given its file list.

    Lets the service fetch only files that exist (no requests spent on 404s): the first
    match of each group, and none of the convention files when `.avivops/context.md` exists,
    because build_context wouldn't use them.
    """
    existing = _by_lower(path for path in tree_paths if not path.endswith("/"))
    avivops = _first(existing, (AVIVOPS_CONTEXT_FILE,))
    groups = (MANIFEST_FILES,) if avivops else (INSTRUCTION_FILES, CONTRIBUTING_FILES, MANIFEST_FILES, README_FILES)
    found = [avivops] if avivops else []
    found += [path for group in groups if (path := _first(existing, group))]
    return found


# ---------------------------------------------------------------------------
# Building the context
# ---------------------------------------------------------------------------

_HEADER = (
    "# Repository context\n\n"
    "Assembled by AvivOps from files on the pull request's base branch."
)


def build_context(files: Mapping[str, str], tree: Sequence[str] | None = None) -> RepoContext:
    """Assemble the `project_context` for one review (D6, Option B; see the module docstring).

    `files` maps each fetched path to its text (missing files are simply absent; blank ones
    count as missing). `tree` is the repository's file list, if fetched. Every source is cut
    to its own budget, and the whole document to TOTAL_MAX_CHARS.
    """
    texts = {path.lower(): (path, text) for path, raw in files.items() if (text := _clean(raw))}

    def pick(group: Sequence[str]) -> tuple[str, str] | None:
        return next((texts[name.lower()] for name in group if name.lower() in texts), None)

    avivops = pick((AVIVOPS_CONTEXT_FILE,))
    instructions = None if avivops else pick(INSTRUCTION_FILES)
    contributing = None if avivops else pick(CONTRIBUTING_FILES)
    readme = None if avivops else pick(README_FILES)
    # Without any file that describes the project, the generic default stands in.
    used_default = not (avivops or instructions or contributing or readme)

    # (label, section, its own budget, already cut). Each budget includes the section's title.
    candidates: list[tuple[str, str, int, bool]] = []
    if avivops:
        candidates.append((avivops[0], avivops[1], AVIVOPS_CONTEXT_MAX_CHARS, False))
    for found, title in (
        (instructions, "Repository instructions for AI assistants"),
        (contributing, "Contributing guide"),
    ):
        if found:
            candidates.append((found[0], _section(f"{title} ({found[0]})", _demote(found[1])), SOURCE_MAX_CHARS, False))
    if manifest := pick(MANIFEST_FILES):
        body = f"~~~~\n{_demote(manifest[1])}\n~~~~"
        candidates.append((manifest[0], _section(f"Dependencies and tooling ({manifest[0]})", body), SOURCE_MAX_CHARS, False))
    if tree:
        title = _section("Repository layout (top two levels)", "")
        layout, cut = _layout(tree, TREE_MAX_CHARS - len(title))  # cut by whole entries, not mid-path
        if layout:
            candidates.append(("file tree", title + layout, TREE_MAX_CHARS, cut))
    if readme:
        candidates.append((readme[0], _section(f"Project overview ({readme[0]})", _demote(readme[1])), SOURCE_MAX_CHARS, False))

    parts = [_HEADER]
    if used_default:
        parts.append(engine_config.DEFAULT_PROJECT_CONTEXT_PATH.read_text(encoding="utf-8").strip())

    sources: list[ContextSource] = []
    omitted: list[str] = []
    remaining = TOTAL_MAX_CHARS - len("\n\n".join(parts)) - 1  # 1: the final newline
    for label, section, budget, already_cut in candidates:
        room = min(budget, remaining - 2)  # 2: the blank line before the section
        if room < MIN_SECTION_CHARS:
            omitted.append(label)
            continue
        text, truncated = _cut(section, room)
        parts.append(text)
        remaining -= len(text) + 2
        sources.append(ContextSource(label, truncated or already_cut))

    markdown = "\n\n".join(parts) + "\n"
    return RepoContext(
        markdown=markdown,
        sources=tuple(sources),
        omitted=tuple(omitted),
        used_default=used_default,
        core_paths_defined=bool(avivops) and bool(load_core_patterns(markdown)),
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_HEADING = re.compile(r"^(#{1,6})(?=\s|$)", re.MULTILINE)


def _demote(text: str) -> str:
    """Move every ATX heading two levels down (at most level 6), so it can't start a `##`
    section, or the `## Core paths` section, of the assembled context."""
    return _HEADING.sub(lambda m: "#" * min(len(m.group(1)) + 2, 6), text)


def _clean(text: str) -> str:
    """Unix newlines, no BOM, no NUL characters, no surrounding blank lines."""
    return text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").strip()


def _section(title: str, body: str) -> str:
    return f"## {title}\n\n{body}"


def _cut(text: str, limit: int) -> tuple[str, bool]:
    """`text` within `limit` characters: cut at a line end when one is close, then marked
    with how much was cut. Returns the text and whether it was cut."""
    if len(text) <= limit:
        return text, False
    head = text[: limit - _MARKER_ROOM]
    line_end = head.rfind("\n")
    if line_end > len(head) // 2:
        head = head[:line_end]
    head = head.rstrip()
    return f"{head}\n… [{len(text) - len(head):,} more characters]", True


def _layout(paths: Sequence[str], limit: int) -> tuple[str, bool]:
    """The top two levels of the tree, folders first, as an indented list within `limit`
    characters, and whether entries were left out. Folders end with "/". Paths may be full
    file paths (a recursive tree) or top-level entries."""
    tops: dict[str, set[str]] = {}
    for raw in paths:
        is_dir = raw.strip().endswith("/")
        parts = [part for part in raw.strip().split("/") if part]
        if not parts:
            continue
        top = parts[0] + ("/" if len(parts) > 1 or is_dir else "")
        children = tops.setdefault(top, set())
        if len(parts) > 1:
            children.add(parts[1] + ("/" if len(parts) > 2 or is_dir else ""))

    def order(name: str) -> tuple[bool, str]:
        return (not name.endswith("/"), name.lower())

    lines: list[str] = []
    for top in sorted(tops, key=order):
        lines.append(f"- {top}")
        lines += [f"  - {child}" for child in sorted(tops[top], key=order)]
    return _cut_lines(lines, limit - _MARKER_ROOM)


def _cut_lines(lines: list[str], limit: int) -> tuple[str, bool]:
    """Whole lines within `limit` characters, then "… N more entries"; and whether any were cut."""
    kept: list[str] = []
    size = 0
    for line in lines:
        if size + len(line) + 1 > limit:
            return "\n".join([*kept, f"… {len(lines) - len(kept)} more entries"]), True
        kept.append(line)
        size += len(line) + 1
    return "\n".join(kept), False


def _by_lower(paths: Iterable[str]) -> dict[str, str]:
    return {path.lower(): path for path in paths}


def _first(existing: Mapping[str, str], group: Sequence[str]) -> str | None:
    return next((existing[name.lower()] for name in group if name.lower() in existing), None)
