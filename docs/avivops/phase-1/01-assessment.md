# 01 — Repository Assessment & Gap Analysis

> AvivOps Phase 1 · Step A (initial assessment) · written 2026-12-13
> Read-only assessment. No code, configuration or infrastructure was changed to produce it.

This document describes how the Intelligent PR Review Assistant works **today**, and what is missing to reach the AvivOps Phase 1 requirements. The architecture that closes the gap is in [02-architecture.md](02-architecture.md).

---

## 1. What the project is today

A **one-shot CLI** that reads a PR described as JSON, runs a LangGraph workflow on Claude, and writes a structured JSON review.

```bash
uv run python analyze_pr.py --pr pr_input.json --output code_review_output.json
```

It has **no** GitHub access, no network server, no persistence, no container and no CI. This was deliberate: the original assignment forbade those things (see `docs/PLAN.md` §4 and §11).

The engineering quality of the core is high: every limit, retry and failure path is explicit, configured in `config.py`, and covered by 158 offline tests.

### 1.1 Directory structure

```
analyze_pr.py                  thin CLI entry point → agent_workflow.cli:run
pr_input.json                  sample PR (Flask rate limiter)
code_review_output.json        sample output
pyproject.toml / uv.lock       uv-managed project, Python ≥ 3.12
requirements.txt               uv export (pip users)
.env.example                   ANTHROPIC_API_KEY (required), JEV_API_KEY, MODEL_MAIN, JEV_THRESHOLD, LANGFUSE_*
docs/PLAN.md                   authoritative design of the review engine
docs/phases.md                 the original implementation log (old "Phase 0–9"; unrelated to AvivOps phases)
langfuse/                      dev-only self-hosted Langfuse (docker compose)
src/agent_workflow/
  cli.py            input checks, traced run, exit codes, atomic write
  graph.py          build_graph(): 7 nodes, routing, parallel analysts, retry cycle, error handlers
  nodes.py          node functions + error handlers
  state.py          ReviewState, GraphInput {raw_pr}, GraphOutput {output, degraded, fallback}
  schemas.py        Pydantic models: PRInput/ChangedFile (input) … ReviewOutput (output)
  preprocessing.py  noise filter, classification, priority, review plan, secret/injection scans
  router.py         classify_pr: hard rules → Jev (optional) → safe fallback
  risk_agent.py     the only ReAct agent (create_agent + explicit middleware)
  tools.py          4 read-only, bounded tools over the PR
  llm.py            the only module that imports the LLM provider (ChatAnthropic)
  scoring.py        complexity, confidence calibration, validation, fallback review
  prompts.py        all prompts
  observability.py  optional Langfuse tracing (dev only)
  config.py         every threshold, budget, model setting
  project_context.md   Flask conventions + core path globs (hard-wired, one file)
tests/test_pipeline.py         158 tests, offline (fake LLMs, mock Jev transport)
```

There are **no** deployment files: no `Dockerfile`, no `.dockerignore`, no Kubernetes manifests, no `.github/workflows/`.

### 1.2 The LangGraph architecture

```
START → parse_pr → classify_pr ─┬─ simple ──────────────────────────────┐
                                │                                       ▼
                                └─ complex ─┬─► architecture_analyst ─► synthesize ⇄ validate → finalize → END
                                            └─► risk_agent (ReAct) ───►
```

| Node | Kind | What it does |
|---|---|---|
| `parse_pr` | Python | Validates input, filters mechanical files, classifies and prioritises files, scans for secrets and prompt injection, builds the review plan and budgets |
| `classify_pr` | Rules + optional Jev + fallback | Chooses `simple` or `complex`. Uncertain cases go `complex`. |
| `architecture_analyst` | 1 Claude call | Architectural impact |
| `risk_agent` | ReAct agent (`create_agent`) | Evidence-backed risks, via 4 read-only tools, with tool/model-call budgets |
| `synthesize` | 1 Claude call | Writes the draft review |
| `validate` | Python | Grounding and consistency checks, at most 1 retry |
| `finalize` | Python | Complexity score, confidence calibration, output assembly; deterministic fallback review if no draft |

### 1.3 Main execution flow (CLI)

1. `cli.main` parses args, loads `.env`.
2. `load_pr` reads ≤ 20 MB, decodes UTF-8, parses JSON, validates against `PRInput` → exit 2 on any problem.
3. Checks `ANTHROPIC_API_KEY` → exit 1 if missing.
4. `build_graph().invoke({"raw_pr": raw_pr})` inside `traced_run` (Langfuse if configured). **Synchronous**, one process, one PR.
5. Writes `ReviewOutput` atomically; prints a summary to stderr.
6. Exit 0 (full), 3 (degraded), 1 (fatal), 2 (invalid input).

Measured cost and time (README): the sample complex PR took **~40 s** and **~$0.19**. A simple-path PR is one low-effort call (a few cents).

### 1.4 Input / output contracts

**Input (`PRInput`)** — only these fields are read; extra keys are ignored:

| Field | Notes |
|---|---|
| `pr_title` | required |
| `pr_description`, `author` | optional, default `""` |
| `changed_files[]` | ≥ 1 item: `path`, `status` (raw string), `lines_added`, `lines_removed`, `diff` (hunks; `null` → `""`) |
| `base_commit`, `head_commit`, `files_changed`, `total_additions`, `total_deletions` | optional; recomputed from diffs anyway |

This is **very close to what GitHub's "List pull request files" API returns** (`filename`, `status`, `additions`, `deletions`, `patch`). The engine already maps `removed → deleted`, treats unknown statuses as `modified`, and treats a missing patch with reported changes as "malformed → complex path". So an adapter from GitHub data to `PRInput` is small and needs **no change to the engine's parsing logic**.

**Output (`ReviewOutput`)**: `risk_level`, `risk_reasoning`, `architectural_impact`, `review_focus_areas` (≤ 6 strings), `complexity_score` (1–10), `confidence` (0–1), `reasoning_trace`. The graph also returns `degraded` (list of failed stages) and `fallback` (bool).

### 1.5 Configuration and environment variables

| Variable | Required | Read by |
|---|---|---|
| `ANTHROPIC_API_KEY` | yes | CLI check; `ChatAnthropic` |
| `JEV_API_KEY` | no | `router.py` (routing only; sends PR content to TypeSafe) |
| `MODEL_MAIN`, `JEV_THRESHOLD` | no | overrides |
| `LANGFUSE_PUBLIC_KEY/SECRET_KEY/BASE_URL` | no | `observability.py` (dev only) |

All other settings are constants in `config.py`. `project_context.md` is read from a fixed path (`config.PROJECT_CONTEXT_PATH`) by `nodes.parse_pr` (core path globs), `prompts.py` (architecture analyst) and `risk_agent.py` (tool context). **It describes Flask** — it is not correct for any other repository.

### 1.6 Existing integrations

| Integration | Status |
|---|---|
| Anthropic (Claude Opus 5.5) | Required. SDK retries transient errors (`max_retries=3`); 401/403 are fatal. |
| Jev (TypeSafe) | Optional router model, plain `httpx`, 3 s timeout, 1 retry |
| Langfuse | Optional, dev only, local docker compose |
| GitHub | **None** |

### 1.7 Logging and observability

- The **reasoning trace** inside the output is the main audit trail (route decision, per-LLM-call tokens and cost, degradations, repairs).
- `stderr` summary lines from the CLI.
- Langfuse (dev only) for nested traces.
- **No** structured application logging (`logging` module is not used), no request IDs, no metrics.

### 1.8 Error handling and retries

Thorough and explicit (PLAN §9): one retry layer per failure type (SDK retries for transient API errors, `RetryPolicy` for schema mismatches, a recovery call in the agent), node error handlers that degrade instead of crash, a deterministic fallback review, and fatal handling for bad keys and bugs. Routing never fails because of Jev. These semantics map cleanly onto a service: *full* → post review; *degraded* → post review with a note; *fatal* → post a short failure notice and log.

### 1.9 Tests

- One module, `tests/test_pipeline.py`, **158 tests**, offline (fake chat models, scripted agent model, `httpx.MockTransport` for Jev). Runs in ~6 s.
- Covers the deterministic layer, both graph paths, agent tools/loop/guards, routing, degradation and the CLI.
- No linting is configured in `pyproject.toml` (a `.ruff_cache` exists locally, so ruff has been run ad hoc).

### 1.10 Dependencies

Runtime: `anthropic`, `httpx`, `langchain`, `langchain-anthropic`, `langchain-core`, `langgraph`, `pydantic`, `python-dotenv`, `regex`. Dev group: `langfuse`, `pytest`. Build backend: `uv_build`. `httpx` and `pydantic` already cover much of what a web service and a GitHub client need.

### 1.11 Current working-tree state — ⚠️ blocker found

`git status` shows an **uncommitted modification to `src/agent_workflow/config.py`** (12 insertions, 222 deletions). It looks like an older version of the file: it removes `MAX_FOCUS_AREAS`, `MODEL_MAIN`, the LLM/agent/Jev/CLI settings, and more.

Verified during this assessment:

| Tree | Result |
|---|---|
| Working tree (with the change) | `import agent_workflow.graph` fails: `AttributeError: module 'agent_workflow.config' has no attribute 'MAX_FOCUS_AREAS'`; pytest stops at collection |
| `HEAD` (`ef7d225`, exported to a scratch folder) | **158 passed** in 5.8 s |

So the committed code is healthy, and the local working tree is broken. This must be resolved (most likely discarded) before any implementation — see Task M0.1 in the roadmap. It was **not** changed during this assessment.

Also untracked: `.DS_Store` (should be git-ignored).

### 1.12 Local tooling observed

`docker` and `kubectl` are installed. `gcloud` is **not** installed. `gh` is authenticated, and the GitHub repository is **public**, default branch `main`.

---

## 2. Gap analysis against Phase 1

| Phase 1 requirement | Today | Gap |
|---|---|---|
| Review triggered on PR opened in a registered repo | Manual CLI run on a JSON file | GitHub App + webhook endpoint + event filtering |
| Review triggered on PR update | — | Handle `synchronize` (new commits), `reopened`, `ready_for_review`; coalesce rapid pushes |
| Analyse PR content | ✅ engine does this | Fetch PR metadata + per-file patches from GitHub, adapt to `PRInput` |
| Analyse repository context | Fixed Flask `project_context.md` | Per-repository context (optional file in the repo) + a generic default; engine must accept context as input instead of a fixed path |
| Usable analysis result | ✅ | — (no analysis improvements needed) |
| Results delivered as PR comments | Writes a local JSON file | Markdown renderer + GitHub comment create/update; safe rendering of model text |
| Simple way to connect repos | — | GitHub App installation link + small landing page |
| Real GitHub integration | — | App JWT → installation tokens, REST client with pagination, rate-limit handling |
| PR events trigger review automatically | — | Webhook receiver, HMAC verification, fast 2xx, background execution (reviews take ~40 s; GitHub expects a response within 10 s) |
| Runs on GKE | — | Dockerfile, Artifact Registry, GKE cluster, manifests, secrets, IAM |
| Reachable from GitHub over HTTPS | — | Static IP, DNS record, Ingress, managed TLS certificate |
| Basic E2E tests + GitHub Actions | Offline unit tests only, no CI | CI workflow (tests), build/push/deploy workflow, E2E workflow against a test repository |
| Production mindset (logging, idempotency, isolation…) | Trace in output only | Structured logs, delivery-ID dedupe, per-installation scoping, graceful shutdown, health probes |

### What does **not** need to change

- The 7-node graph, routing, agent, tools, scoring and failure semantics.
- `PRInput` / `ReviewOutput` schemas.
- The CLI (it stays as a local/debug entry point and keeps its tests).

### What needs a small, explicit change in the engine

1. **Project context as an input.** Today three modules read a fixed file. The service needs a per-repository context. The smallest change is an optional `project_context` field in `GraphInput`/`ReviewState`, defaulting to the current file for the CLI. This is a state-schema change, so `docs/PLAN.md` (§4, §6, §13) must be updated when we do it.
2. **A generic default context.** The Flask file must not be applied to other repositories. Ship a short, generic default (no core paths), and keep the Flask file as the CLI sample.
3. **`docs/PLAN.md` §4 and §11** say "no GitHub access" and "no persistence/server". These were assignment constraints. A short "AvivOps" addendum to PLAN.md should record the new scope, so the authoritative plan matches reality (per CLAUDE.md, updated only once the change is approved).
