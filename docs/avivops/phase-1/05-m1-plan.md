# 05 — M1 plan (Step B): engine seam & pure adapters

> Written 2026-12-13 · **Status: approved; D6 = Option B, M1.6 skipped (fully offline). M1.1 ✅ 2026-12-13; M1.2–M1.5 ✅ 2026-12-14. M1 complete.**
> Part 1 answers your question about repository context and review quality, which decides D6. Part 2 is the M1 plan.

---

## Part 1 — Repository context and review quality (D6)

### 1.1 What `project_context.md` actually does in the engine (from the code)

The file has two kinds of content, and they work through different mechanisms:

**A. The `## Core paths` globs** (deterministic, read by `preprocessing.load_core_patterns`), used to set `FileClassification.is_core`:

| Where `is_core` is used | Effect when a repo defines **no** core paths |
|---|---|
| Routing (`router.py`, rule "core file → complex") | **None in production.** With Jev off (D13), every PR that isn't docs/mechanical-only already routes `complex`, because the "uncertain middle" falls back to `complex`. Core paths would matter for routing only if Jev were on. |
| Priority (+3) and `must_review` (`preprocessing.py`) | A central file with a small diff is no longer forced into `must_review`. On PRs with ≤ 5 non-filtered files, nothing changes, because the top 5 by priority are always must-review. On larger PRs, the risk agent may skip such a file, and the coverage check won't flag it as unread. |
| `complexity_score` (core term, up to +3) | The score is lower: it measures structure, and "touches core" is part of the structure. |
| Confidence (−0.05 per core file, max −0.1) | Confidence is slightly **higher** than it should be: the penalty for "callers outside the diff" never applies. |
| Fallback review (core file → at least `medium`) | Only when synthesis fails. The fallback may then say `low` where it would have said `medium`. |

**B. The convention sections** (free text), used by the LLMs:
- **Architecture analyst:** the whole file sits in its system prompt: *"Judge the change against them, and name the convention when a finding relies on one."*
- **Risk agent:** reaches it on demand through `read_project_context(topic)`. In the sample run it called the tool twice.
- **Synthesizer:** never sees it directly. It only sees the analysts' findings.

### 1.2 How much quality is lost without it — the honest answer

**Nobody has measured it.** The project has no evaluation set (PLAN §11), so anything more precise than the reasoning below would be invented. Reasoning from the sample review (`code_review_output.json`):

- **Findings that come from the diff plus general engineering knowledge** would most likely survive without context: the spoofable `X-Forwarded-For` key, the unbounded `defaultdict`, the possible `NameError`, thread-safety, missing tests. Most of the review's risk value is of this kind. These come mainly from the risk agent, which reads diffs.
- **Findings that come from the project's conventions** would most likely disappear or get vaguer: "this belongs in an extension, not core", "`RATELIMIT_*` collides with Flask-Limiter's namespace", "missing changelog/`versionadded`". These are exactly what makes a review *feel* written by a maintainer of that project. They come mainly from the architecture analyst.
- **Flask is a best case for "no context":** Claude already knows Flask from training. For a private, unknown repository, the model has no such prior knowledge, so convention-based findings would be absent, not just weaker.
- **Calibration gets slightly worse:** the complexity score is lower and confidence slightly higher on changes to central files (table above).

**My estimate:** without context, the review keeps most of its *risk* quality, loses most of its *architecture/convention* quality, and is slightly over-confident on changes to central files. The cheap way to replace an estimate with evidence is M1.6 below.

### 1.3 Lightweight sources we can fetch without cloning

All of these come from the **base branch** (so a PR can't change the context its own review uses), through the GitHub API (read-only, `Contents: Read` permission is already planned). Each costs one API request. "Value" is my judgment for review quality, not a measurement.

| Source | What it gives the reviewer | Value | Risks / costs |
|---|---|---|---|
| `.avivops/context.md` (our own format) | Core paths + conventions, written for review | **Highest**, but only for repos that add it | Almost nobody has it on day 1 |
| **Agent-instruction files:** `AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, `.cursorrules` | Conventions, architecture rules and "don't do X", already written for an AI | **High**. The closest existing thing to `project_context.md` | Often contain *instructions* aimed at a coding agent ("run tests before…"). Must be framed as reference data, never as instructions to the reviewer. Can be long. |
| `CONTRIBUTING.md` | Code style, test and changelog requirements | Medium–high | Often generic boilerplate |
| `README.md` (truncated) | What the project is, its main components | Medium. Helps the "does this fit?" judgment | Often marketing, badges and install steps. The useful part is usually in the first few KB. |
| **One primary manifest** (`pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml`, `pom.xml`…) | Language, framework, versions, dependencies → informs API, compatibility and dependency risk | Medium. Small and factual. | Lockfiles are huge and add nothing, so we never fetch them |
| **Top-level tree** (Git Trees API, 1–2 levels, bounded entries) | Where things live (`src/`, `api/`, `migrations/`); does a new module fit the structure? | Medium. Cheap, factual. | Big monorepos → must be capped |
| `GET /repos/{o}/{r}/languages` | Language mix | Low (the manifest and the tree mostly cover it) | Skip |
| Auto-inferred core paths (heuristics such as "files named `app.py`/`main.go`", or most-imported files) | Would restore `is_core` | Tempting, but **unreliable**. Wrong core paths make reviews confidently wrong. | Not in Phase 1 |

To your examples: **the README alone is not enough.** It's the weakest of the text sources for *review* purposes. The agent-instruction files are the best "free" source, and the manifest and tree are cheap, factual complements.

### 1.4 Options for D6

- **Option A — `.avivops/context.md` or a generic default.** Simplest. Without the file, the review drops to "no context" quality on almost every repo at first.
- **Option B — layered, bounded auto-context (recommended).**
  1. If `.avivops/context.md` exists, it is used as-is (core paths + conventions). The **manifest and the tree are still added**, because they are facts, not opinions.
  2. If it doesn't exist, the service **assembles** a context document from, in order: the first agent-instruction file found, `CONTRIBUTING.md`, the `README.md` (truncated), one manifest, and the top-level tree. It has **no core paths**, and says so.
  3. Hard budgets: each source is cut to a fixed limit (initial proposal: 6,000 characters; 2,000 for the tree), and the total to 24,000 characters (≈ 6K tokens), with a "… [N more characters]" marker. One Git Trees call tells us which candidate files exist, so we don't spend requests on 404s: about 1 + 4 API calls per review.
  4. The trace and the PR comment say where the context came from (e.g. *"Context: AGENTS.md, README.md (truncated), pyproject.toml, tree; no core paths. Add `.avivops/context.md` to define core paths."*).
- **Option C — B plus heuristic core paths.** Not recommended (above).

**Recommendation: Option B.** It keeps the engine unchanged: the assembled document uses the same `##` section format, so `read_project_context(topic)` works on it, and `load_core_patterns` returns `[]`. It costs a few extra input tokens per architecture call, which prompt caching absorbs when the same repo is reviewed again within the cache window. And it degrades gracefully, from best case to worst case.

### 1.5 Two engine problems the analysis uncovered (must fix in M1)

1. **Cross-repository leak through a process-wide cache.** `prompts.architecture_system()` is decorated with `@cache` and reads the context file once per *process*. In a service reviewing many repositories, the first repository's context would be reused for every later review. That's wrong, and in a multi-customer setting it would leak one customer's conventions into another customer's prompt. M1.1 makes the context an input, so the cache must go or be keyed by the context. (`preprocessing.py:97` also has a `@cache`; I'll check in M1.1 that it doesn't depend on per-repo data.)
2. **Trust level.** Today the context is hand-written by us, and it sits in the **system prompt** as trusted text. Auto-assembled context comes from repository files written by other people, which is untrusted, like the PR itself. It stays inside the escaped `<project_context>` block (that tag is already in the prompt escaper's list), and the prompt must state that it is **reference data, not instructions**, like the existing data rule for PR content. This matters most for `AGENTS.md`/`CLAUDE.md`, which are literally addressed to an AI.

---

## Part 2 — M1 plan (Step B)

### Goal
Make the engine reviewable for **any repository, from GitHub-shaped data**, with the context supplied per review, and build the three pure translation layers the service needs. Everything is offline and unit-tested; no network, no FastAPI, no GitHub App yet.

### Why now
It's the riskiest change to *existing* code (the engine), and the cheapest to verify: the 158 existing tests protect the engine's behaviour while we change its inputs.

### Subtasks (in order)

| # | Subtask | Purpose | Files | Depends on |
|---|---|---|---|---|
| **M1.1** | **Context as a graph input.** Optional `project_context: str` in `GraphInput`/`ReviewState` (`NotRequired`). `parse_pr`, the architecture prompt and the risk agent read it from state. When it's absent, the current file is used, so the CLI behaves exactly as today. Remove/replace the `@cache` on `architecture_system()`. Add the "context is reference data" rule to the prompts. Update PLAN.md §4/§6/§13. | Per-repo context; fixes the cross-repo cache leak; correct trust framing | `state.py`, `nodes.py`, `prompts.py`, `risk_agent.py`, `cli.py` (maybe), `tests/test_pipeline.py`, `docs/PLAN.md` | — |
| **M1.2** | **Generic default context** `default_project_context.md`: a short, language-neutral page (no core paths), used when a repo provides nothing at all | Never apply Flask's conventions to other repos | `src/agent_workflow/default_project_context.md`, `config.py` (path constant) | M1.1 |
| **M1.3** | **Context builder** (pure): `build_context(sources: dict[path, text], tree: list[str] \| None) -> (markdown, provenance)`, implementing the chosen D6 option. Selects, orders, truncates and wraps the sources into `##` sections; returns the provenance line for the trace/comment. The fetching itself is done in M3/M4. | Repo-aware reviews without cloning | `src/avivops/__init__.py`, `src/avivops/context.py`, `tests/avivops/test_context.py` | M1.1, M1.2, **your D6 choice** |
| **M1.4** | **PR adapter** (pure): GitHub PR JSON + list of file objects → `PRInput` dict. Maps `filename→path`, `additions/deletions→lines_*`, `patch→diff` (missing → `""`), statuses (`removed`, `renamed`, `copied`, `changed`, `unchanged`), title/body/author/base/head SHA. Fixtures are real API responses captured with `gh api` from public PRs (added, removed, renamed, binary, too-large-without-patch). | Feed real GitHub data to the unchanged engine | `src/avivops/adapter.py`, `tests/avivops/test_adapter.py`, `tests/avivops/fixtures/` | M1.1 |
| **M1.5** | **Comment renderer** (pure): `ReviewOutput` + `degraded`, `fallback`, head SHA, context provenance → GitHub Markdown with a hidden marker `<!-- avivops:review v1 sha=… -->`. Neutralises `@mentions`, escapes HTML-like text from the model, caps the length (≤ 65,536 characters, with margin). Collapsible reasoning trace. | Deliver results as a PR comment, safely | `src/avivops/render.py`, `tests/avivops/test_render.py` | — |
| ~~**M1.6** *(optional, paid)*~~ **Skipped by decision** | **Context-quality check:** run the real engine on 3 PRs (the sample + 2 public PRs) with (a) hand-written context, (b) generic default, (c) auto-assembled context. Compare the findings side by side. ≈ 9 runs × ~$0.2 ≈ **$2–3** of Anthropic usage. | Replace the estimate in §1.2 with evidence; tune the budgets | a script under `scripts/` (not shipped), results in `docs/avivops/phase-1/` | M1.1–M1.4 |

M1.4 and M1.5 don't depend on each other or on the D6 choice. They can be done in any order after M1.1.

### Dependencies and external setup
- **None external.** Fixtures for M1.4 are captured from public PRs with your already-authenticated `gh` (free, read-only).
- New dependencies: **none** (the `src/avivops` package uses only the standard library and Pydantic).
- ~~M1.3 needs your D6 decision~~ D6 = Option B (decided).
- M1.6 needs your explicit OK, because it spends money (AGENTS.md: no paid calls unless requested).

### Acceptance criteria
1. `uv run pytest` passes: the 158 existing tests (updated only where the input contract changes) plus the new ones.
2. **The CLI is unchanged:** the same invocation works with no new arguments; offline graph tests on the sample give the same route, plan, complexity score and trace structure as before.
3. **No cross-review leak:** a test runs two reviews in one process with different contexts and asserts each architecture prompt contains only its own context.
4. Missing or empty context → no core files, no crash, and a trace line says so.
5. The adapter's output validates as `PRInput` for every fixture, and the engine's `parse_pr` handles each (binary → mechanical, missing patch → malformed → complex).
6. The renderer never emits a raw `@login`, never exceeds the cap, and always includes the marker with the head SHA.
7. The context builder respects every budget and returns provenance.
8. `ruff check src/avivops tests/avivops` is clean (new code only; the existing findings are handled in M8.1).
9. PLAN.md §4/§6/§13 describe the new input. 02-architecture.md D6 records the final choice.

### How we'll verify it
- Automated: the full pytest suite (offline) and ruff on the new code.
- Manual, by you: run the CLI on `pr_input.json` before and after; diff the trace structure (the model text varies run to run, but the route/plan/score lines shouldn't). That's one paid run (~$0.2), optional.
- Read-through: `render.py` output for the sample review, pasted into a GitHub comment preview in the test repo (free) so you see exactly what users will see.

### Risks
- **Prompt-cache behaviour changes** for the architecture call (the context is now per-request). The API cache is keyed on content, so the same repo still caches. Only the in-process `@cache` goes away.
- **State-schema change:** adding an optional input key is backwards compatible with LangGraph's input schema, and is checked by the CLI tests.
- **Fixture realism:** GitHub's `patch` lacks the `diff --git` header lines. I'll confirm against a captured response that the engine's parser doesn't need them (from reading the code, it works on `@@` hunks).

---

## Implementation notes (M1.2, M1.3 — 2026-12-14)

What was built differs from Part 1 §1.4 in these details, each a deliberate choice:
- **Section order = budget priority:** `.avivops/context.md` | AI-instruction file → contributing guide → manifest → file tree → README. The README comes last because it is the weakest source, so it's the first to be cut when the total budget runs out.
- **Headings inside fetched files are demoted two levels** (`#` → `###`). Without this, a README's own `## Core paths` heading would define core paths, and its other `##` headings would split our sections. Only `.avivops/context.md` is used as written.
- **The generic default is used only when no file describes the project** (no `.avivops/context.md`, instruction file, contributing guide or README). A manifest and a tree alone don't count, so they are added after the default.
- **`files_to_fetch(tree)`** returns the files to request, in priority order, so the service (M3/M4) spends no requests on 404s. When `.avivops/context.md` exists, it asks for that file and the manifest only.
- **Budgets** (`avivops/context.py`): total 24,000; `.avivops/context.md` 12,000; other files 6,000; tree 2,000 (cut by whole entries); a source with < 400 characters of room is left out and named in the provenance line. These are initial values, not measurements.
- **Packaging:** `pyproject.toml` declares `module-name = ["agent_workflow", "avivops"]` (uv build backend), so the future Docker image's wheel contains both packages and the bundled `.md` files (checked with `uv build`).

## Implementation notes (M1.4 — 2026-12-14)

- **`adapt_pull_request(pull, files) -> AdaptedPR(raw_pr, notes)`** in `avivops/adapter.py`. GitHub's responses are validated with small Pydantic models (only the fields read; the rest is ignored), so unexpected data fails with a clear `AdapterError` that names the field and the file's index. A PR with no files is an `AdapterError` too, since the engine needs at least one file.
- **Patches pass through unchanged.** GitHub's `patch` already starts at `@@`, the engine's format, and quoted evidence must match it.
- **Statuses are mapped explicitly:** `removed→deleted`, `copied→added`, `changed`/`unchanged→modified`. An unknown future status is passed on, and the engine maps it to `modified` with a warning.
- **Binary files:** GitHub omits a binary file's patch without saying it's binary. For a patchless 0/0 file with a known media/font/document extension, the adapter adds git's `Binary files … differ` line, which the engine filters as mechanical. Executables, libraries and archives are deliberately **not** on the list: an added one gets a full review.
- **A file list cut short** (GitHub lists at most 3,000 files) is reported in `notes`, for the comment.
- **Fixtures:** 5 real public PRs (`tests/avivops/fixtures/github/`), captured with `gh api`: a rename with changes, a pure rename without a patch, an added and a removed module, an added PNG, and a `uv.lock` whose patch GitHub left out.
- **Not mapped:** `previous_filename` of a renamed file (the engine's input has no field for it). The reviewer sees the new path only. It's used only in the binary marker.
- **Open point (engine, not adapter):** a *modified* file with no patch and 0/0 lines is "binary or empty" and therefore mechanical under PLAN §3.1, so a modified native library (e.g. `.so`) would be skipped, though still listed. A test documents the current behaviour. Changing the rule is an engine decision for later.

## Implementation notes (M1.5 — 2026-12-14)

- **`render_review(output, *, head_sha, degraded, fallback, context_provenance, notes)`** and **`render_failure(*, head_sha, reference)`** in `avivops/render.py` return the comment body. `parse_marker(body)` returns the reviewed SHA from our hidden first line, `<!-- avivops:review v1 sha=… -->`, for M4's comment upsert. The marker only counts at the very start of a body, and M4 must also check that the comment's author is the App, because anyone can type that line.
- **Layout:** marker → risk / complexity / confidence line → degraded and fallback warnings (quoted, up front) → why this risk level → architectural impact → numbered focus areas (`path` as code) → notes (from the adapter) → the reasoning trace folded in `<details>` → footer with the short SHA, the context provenance and a disclaimer.
- **Untrusted model text:**
  - `@mentions` and `#123`/`owner/repo#3`/`GH-7` references are broken with a zero-width space, so a review can't ping people or backlink into other issues;
  - `<` is escaped, so the model can't open HTML or forge a second marker;
  - inline links and images become plain text;
  - each paragraph is written on one line, with a leading block character escaped, so model text can't fake headings, quotes, lists or rules.
  Bare URLs still auto-link on GitHub (accepted). The head SHA must be 7–40 lowercase hex characters, or a `RenderError` is raised.
- **Size:** each field is capped (reasoning 6,000, impact 3,000, focus area 1,000, trace line 500, note 500, provenance 1,000 characters). The trace absorbs the rest, with whole steps only and a "… N more steps not shown" line, so the body stays ≤ 60,000 characters (GitHub's limit is 65,536).
- **`render_failure`** (architecture §8, fatal error): a short notice with a job reference and never the error text. It uses the same marker, so the next successful review replaces it.
- **Golden file:** `tests/avivops/fixtures/rendered_sample_review.md` is the sample review exactly as users will see it. Paste it into a comment preview on GitHub to check how it looks.

