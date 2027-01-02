# Intelligent PR Review Assistant · AvivOps

An AI pull-request reviewer built with LangGraph and LangChain on Claude. One review engine has two front-ends:

- **AvivOps**, a GitHub App service on Google Kubernetes Engine. Install the App on a repository, and every opened or updated pull request gets **one review comment**, updated in place on each push.
- **A one-shot CLI**: a PR as JSON in, a structured review as JSON out (`risk_level`, `risk_reasoning`, `architectural_impact`, `review_focus_areas`, `complexity_score`, `confidence`, `reasoning_trace`).

The engine's design is in [`docs/PLAN.md`](docs/PLAN.md). The service's architecture and decisions are in [`docs/avivops/phase-1/`](docs/avivops/phase-1/README.md), its deployment from Git (Terraform, Helm, GitHub Actions) in [`docs/avivops/phase-2/`](docs/avivops/phase-2/README.md), and the [runbook](docs/avivops/phase-1/runbook.md) is for when something breaks or is due.

## Architecture

```mermaid
flowchart TB
    subgraph GH["GitHub"]
        DEV["Developer opens or<br/>pushes to a PR"] --> REPO[("Repository with the<br/>AvivOps App installed")]
        API["GitHub REST API"]
    end

    subgraph GCP["Google Cloud · us-central1"]
        LB["HTTPS Ingress<br/>api.avivops.com<br/>static IP · managed certificate"]
        subgraph POD["GKE Autopilot · namespace avivops · 1 pod"]
            direction LR
            WEB["FastAPI<br/>POST /webhooks/github<br/>signature · filter · allowlist"] -->|"202, enqueue"| Q[["In-process worker queue<br/>per-PR coalescing"]]
            Q --> JOB["Review job<br/>GitHub client → adapter"]
            JOB --> ENG["LangGraph review engine<br/>agent_workflow"]
            ENG --> RND["Comment renderer"]
        end
        SM["Secret Manager"] -.->|"mounted as files"| POD
        AR["Artifact Registry"] -.->|"image"| POD
        POD -.->|"JSON logs"| LOG["Cloud Logging<br/>+ alert policies → email"]
    end

    REPO -->|"pull_request webhook<br/>HMAC-signed"| LB --> WEB
    JOB <-->|"installation token, PR files,<br/>repository context"| API
    RND -->|"one PR comment,<br/>updated in place"| API
    ENG <-->|"Claude API"| ANT["Anthropic"]

    subgraph CI["GitHub Actions"]
        CIY["ci.yml<br/>every PR: ruff, tests,<br/>image + smoke test"]
        DEP["deploy.yml<br/>merge to main: build, push,<br/>helm upgrade"] --> E2E["e2e.yml<br/>real PR in a sandbox repo"]
    end
    DEP -.->|"keyless (Workload<br/>Identity Federation)"| AR
    DEP -.-> POD
    E2E -.->|"resume → test → restore"| LB
```

### How a review flows
1. GitHub sends a signed `pull_request` webhook (opened, synchronize, reopened, ready for review) to `https://api.avivops.com/webhooks/github`.
2. The service checks the HMAC signature on the raw body, the size and headers, skips drafts and closed PRs, and checks the repository owner against a **deny-by-default allowlist** before anything costs money. It answers `202` in milliseconds.
3. A bounded in-process queue runs one job per PR at a time. A newer push replaces a queued job and makes a running one stop before posting.
4. The job gets a short-lived installation token for that one repository, then fetches the PR, its files and the repository's context (`.avivops/context.md` or a few standard files, read from the **base** branch so a PR can't rewrite its own instructions).
5. An adapter turns that into the engine's input; the **unchanged LangGraph engine** reviews it; a renderer writes Markdown with a hidden marker (mentions neutralised, length capped).
6. The job re-checks that the PR is still on the same commit, then creates or updates **its one comment**. Failures post a short notice that lets the same commit be retried.

Nothing is stored: no database, no disk writes; GitHub is the source of truth. Logs hold IDs, outcomes and timings only, never diffs, PR text, tokens or keys.

## Deploy, CI/CD and E2E

The whole backend is declared in this repository, and a merge to `main` applies it:

| Layer | Declared in | Applied by |
|---|---|---|
| Google Cloud: cluster, image registry, secret objects and their access, static IP, DNS record, alerts | Terraform, [`infra/production/`](infra/README.md) | `deploy.yml`, before the app |
| The Kubernetes objects, and whether the service is paused or live | A [Helm chart](deploy/helm/avivops/README.md) and [`values-production.yaml`](deploy/helm/values-production.yaml) | `deploy.yml` |
| The CI identities, their roles and Terraform's state bucket | Terraform, [`infra/bootstrap/`](infra/README.md) | By hand, rarely: CI can't widen its own access |

| Workflow | When | What |
|---|---|---|
| [`ci.yml`](.github/workflows/ci.yml) | Every PR (required by the `main` ruleset) | `ruff check .`, the offline test suite, a linux/amd64 image build and a container smoke test (non-root, read-only, `/healthz`, unsigned webhook 401, graceful SIGTERM). If the infrastructure changed, a read-only Terraform plan ([`infra.yml`](.github/workflows/infra.yml)). No secrets |
| [`deploy.yml`](.github/workflows/deploy.yml) | A merge to `main`; or on demand. Each half runs only if its files changed since the last run, or if that run didn't succeed | CI → **Terraform apply** (refuses to delete or replace anything; a failure stops the deploy) → keyless Google auth (Workload Identity Federation) → build → smoke test of that exact image → push `:<commit sha12>` → `helm upgrade`, which applies **the state declared in Git, including paused or live**, and rolls back a failed rollout |
| [`e2e.yml`](.github/workflows/e2e.yml) | After every run that deployed something; or on demand. Never on PRs | Resumes the workload if paused, opens a small docs PR in a sandbox repository, expects one AvivOps comment for the head commit, pushes again and expects the **same** comment updated, cleans up, and pauses again in a separate job that always runs |
| [`drift.yml`](.github/workflows/drift.yml) | Every Monday; or on demand | A read-only Terraform plan that fails if production differs from `main`. It changes nothing |

Rollback is a revert PR ([emergencies](deploy/helm/avivops/README.md#roll-back)). What must still be set up by hand (the project and billing, the domain, the GitHub App, secret values, the alert email address) is listed with reasons in the [manual prerequisites](docs/avivops/phase-2/04-manual-prerequisites.md).

## Running costs, pause and resume

The workload is **paused by default** (no load balancer, no pod). It is resumed for a demo with a PR that sets `live: true` in [`values-production.yaml`](deploy/helm/values-production.yaml), and paused with one that sets it back. The script is for the E2E and emergencies; what it changes lasts until the next deploy:

```bash
deploy/workload.sh status    # paused | live
deploy/workload.sh resume    # waits until HTTPS is stable (~5 min)
deploy/workload.sh pause
```

| | Cost (us-central1) |
|---|---|
| Paused (the reserved IP only) | ≈ $0.24/day |
| Live (load balancer + pod; the IP is then free) | ≈ $0.04/hour |
| One E2E run from paused | ≈ $0.03 (≈ $0.007 GCP + two reviews on Anthropic) |
| One review (Anthropic) | ≈ $0.01 for a small docs PR; ≈ $0.19 for the sample complex PR |
| GKE cluster fee | covered by the GKE free tier (one Autopilot cluster) |

A ₪70/month GCP budget alerts by email; three Cloud Monitoring alerts email on a service error, a container restart, or the workload being left live for more than 4 hours ([`deploy/monitoring/`](deploy/monitoring/)).

## Security and data
- **Data processors:** GitHub, Google Cloud and Anthropic. PR content (titles, descriptions, patches, the context file) goes to Anthropic for the review; nothing else leaves the pod. Jev and Langfuse are off in production.
- **Secrets** live only in Secret Manager and reach the pod as read-only files through Workload Identity; CI has no keys at all (Workload Identity Federation, restricted to this repository, `main` and the `production` environment).
- The container runs as non-root on a read-only filesystem; PR content is treated as untrusted data throughout ([architecture §7](docs/avivops/phase-1/02-architecture.md#7-security-boundaries)).

## Service limitations
- **One replica, in-memory queue:** a restart loses queued reviews, and webhooks sent while paused or during a deploy are lost; redeliver them or push again.
- **Paused by default:** reviews happen only while the workload is live.
- **The allowlist decides who gets reviews**; the App is installable by anyone but reviews nothing for other accounts.
- One environment (production) plus a sandbox repository; no staging. What a later phase could add is in [architecture §9](docs/avivops/phase-1/02-architecture.md#9-phase-1-vs-future-extensions).

## The CLI

You need **Python 3.12 or newer**. Run every command from the repository root.

```bash
# with pip
python3 -m venv .venv && source .venv/bin/activate   # python3 must be 3.12 or newer
pip install -r requirements.txt          # also installs this project (the `-e .` line)

# or with uv
uv sync

cp .env.example .env                     # then set ANTHROPIC_API_KEY (required) and, optionally, JEV_API_KEY

python analyze_pr.py --pr pr_input.json --output code_review_output.json   # with uv: uv run python analyze_pr.py …
```

The review of the provided mock PR is in [`code_review_output.json`](code_review_output.json).

| Exit code | Meaning |
|---|---|
| 0 | Full review written |
| 3 | Degraded review written: a stage failed, and the trace says which. If no model review was available, stderr also says it's a rule-based fallback review. |
| 2 | Invalid input (unreadable, over 20 MB, not UTF-8, not JSON, or not the expected format). Nothing is written. |
| 1 | Fatal error: a missing or rejected API key, a bug, or an unwritable output path. In the last case the review is printed to stdout instead. |

**Cost and time** (measured on 2026-11-21; the costs are estimates from list prices): the mock PR took 40 s and ≈ $0.19 (architecture analyst ≈ $0.06, risk agent ≈ $0.09 over 3 calls, synthesis ≈ $0.05).

## The review engine

### How it works

```mermaid
flowchart TD
    start([start]) --> parse_pr
    parse_pr --> classify_pr
    classify_pr -. simple .-> synthesize
    classify_pr -. complex .-> architecture_analyst
    classify_pr -. complex .-> risk_agent
    architecture_analyst --> synthesize
    risk_agent --> synthesize
    synthesize --> validate
    validate -. "fails: 1 retry" .-> synthesize
    validate -. passes .-> finalize
    finalize --> finish([end])
```

- **`parse_pr`** (code) validates the input, filters mechanical files (lockfiles, generated code, pure renames), classifies and prioritises each file, scans for secrets and prompt-injection text, and sets the budgets.
- **`classify_pr`** picks a path. **Simple:** one Claude call reviews the small diff directly. **Complex:** an architecture analyst (one call) and a risk agent (a ReAct loop with tools) run in parallel, then `synthesize` merges their findings.
- **`validate`** (code) checks that the draft is grounded: real file paths, a risk level consistent with the verified findings. If it fails, `synthesize` gets one retry with the feedback.
- **`finalize`** (code) computes the complexity score, calibrates the confidence and assembles the output.

**Routing** has three layers ([§3.3](docs/PLAN.md#33-routing-classify_pr)):
1. **Hard rules**, which Jev can't override. Docs- or mechanical-only changes go simple. Core files, new or deleted modules, scan hits, more than 3 code files or more than 50 changed code lines go complex.
2. **Jev**, TypeSafe's decision model, for the uncertain middle only: small code changes the rules can't judge. It returns P(simple), and the PR goes simple only at P ≥ 0.85.
3. **The fallback:** without `JEV_API_KEY`, or on any Jev failure (a timeout after 2 attempts, an error, an unexpected answer), the PR goes **complex**. A missed risk costs more than a few cents of extra review.

**Failures** ([§9](docs/PLAN.md#9-edge-cases--error-handling)):
- A failed analyst is dropped, and the review continues without it, at a capped confidence.
- When no model review is available (synthesis failed, or both analysts did), a deterministic rule-based review is written, with confidence fixed at 0.2. Both cases exit 3.
- A rejected API key or a bug stays fatal (exit 1), so it's never hidden behind "degraded".

### Design choices and trade-offs

**Why LangGraph.** A review here is a workflow, not one prompt: it branches on the PR, runs two analyses at once, loops back once when validation fails, and recovers from a failed stage. All of it shares typed state. LangGraph makes each of those an explicit, testable graph feature instead of hand-wired calls ([§2](docs/PLAN.md#langgraph-features-and-why-each-one-is-used)):

| Feature | Used for |
|---|---|
| Typed state with `operator.add` reducers | Both parallel branches append to the trace and the degraded list safely |
| Conditional edges | The route after `classify_pr`, and retry-or-finish after `validate` |
| Static fan-out and fan-in | The analysts run together, and `synthesize` waits for both. `Send` isn't used: there are always exactly two branches. |
| A bounded cycle | `synthesize ⇄ validate`, with at most 1 retry |
| `RetryPolicy` | Re-running a single-call node only when its output doesn't match the schema |
| Node error handlers with `Command(goto=…)` | Degrading a failed stage and continuing the run |
| A subgraph | The risk agent: `create_agent` returns its own compiled graph |
| Input and output schemas | Callers see `{raw_pr}` in and the review out; everything else stays internal |

**An agent only where exploring pays off.** The risk agent is the only agent. It decides which files to read and what to search, using 4 read-only, bounded tools (`list_changed_files`, `read_file_diff`, `search_diff`, `read_project_context`). It's built with `create_agent`, with only the middleware that solves a real need: tool and model call limits, tool-error handling, refusal handling and prompt caching. The architecture analysis and the synthesis need no exploration, so each is one structured call. Parsing, routing rules, validation and scoring are plain Python: facts are computed in code, and the LLM does the judging.

**Alternatives rejected** ([§2](docs/PLAN.md#alternatives-considered)):
- **A single agent for everything:** simpler, but it mixes responsibilities and its output is harder to validate.
- **A three-lane design with a per-file pre-scan via `Send`:** dropped as over-engineered after a senior engineer's review. The risk agent already reads diffs on demand.
- **A hand-built ReAct loop:** `create_agent` already provides and tests about 150 lines of it.
- **Claude as the router:** it can't give a calibrated probability to threshold on.

**Grounding and confidence.** Every risk finding must quote diff evidence. A finding whose quote isn't in that file's diff loses its "verified" mark and one severity level. Confidence starts from the model's own value, then deterministic penalties and caps apply: unread must-review files, truncated diffs, disagreement between the analysts, a validation retry, core files whose callers aren't in the diff, unverified findings ([§8](docs/PLAN.md#8-synthesize-validate-finalize)). PR content is treated as data, never as instructions.

**Extra libraries and services:**
- **Jev (TypeSafe):** a decision model that returns a probability for one yes/no question, in 0.2–0.7 s for about $0.00003 a call. With `JEV_API_KEY` set, only uncertain-middle PRs are sent to it: the title and description, cut to length, and up to 8,000 characters of code hunks. PRs with a detected secret are never sent. TypeSafe's docs say Jev isn't trained on customer data. They state no retention period, and zero data retention is offered to enterprise customers only.
- **`regex`:** the risk agent's `search_diff` runs model-written patterns over untrusted text, and `regex` adds a timeout that Python's `re` lacks.
- **`httpx`:** the Jev client, with our own timeout and a single retry.
- **`anthropic`:** its error classes decide which failures degrade the review and which are fatal.
- **Pydantic** for every schema, and **python-dotenv** to load `.env`.

### Limitations and what isn't built

- **It sees only the diff:** no code outside it, no test results, no project history ([§4](docs/PLAN.md#4-context-sources--limitations)). Confidence is capped where this matters, and points it can't check become "verify …" focus areas.
- **`complexity_score` measures structure** (size, spread, core files, new modules), not how subtle a change is.
- **The evidence check is a substring match.** It proves the quote exists in the diff, not that the reasoning about it is right. Quotes under 12 characters never count as verified.
- **Tested offline only, never seen on the real API:** a refusal, a schema mismatch after the retry, a 5xx or 429 after the SDK's retries, the agent hitting its step limit, and a failed synthesis retry. If the risk agent fails, the usage it already spent isn't counted.
- **Not built** ([§11](docs/PLAN.md#11-deliberately-not-built)): checkpointing or memory (this is a one-shot CLI; they'd earn their place with follow-up questions, resuming, or human-in-the-loop via `interrupt()`), a vector DB or RAG (the project context is one page; full-repository access would justify it), streaming, and an evaluation set.


## Development

- **Tests:** `uv run pytest` runs offline, with no API key and no network: fake LLMs, a scripted agent model, a mock Jev transport, a fake GitHub (`httpx.MockTransport`), and fake `helm`/`kubectl`/`curl` for the deploy scripts. The chart tests need Helm 4.3.3 on the `PATH`. `uv run ruff check .` lints the whole repository. Both run in `ci.yml`.
- **The service locally:** `uv run --env-file .env uvicorn avivops.app:app --port 8000`, with the App's settings in `.env` (see `.env.example`); GitHub reaches it through a smee.io channel ([checklist](docs/avivops/phase-1/04-external-setup-checklist.md#additional-services)). The container runs `python -m avivops`.
- **The E2E by hand** (paid, against a live workload): [chart README](deploy/helm/avivops/README.md#e2e-after-every-deploy).
- **Dependencies:** after changing `pyproject.toml`, regenerate the pinned list with `uv export --no-dev --no-hashes --format requirements.txt --frozen -o requirements.txt`.
- **Graph diagram:** `uv run python -m agent_workflow.graph` writes `workflow.png` (git-ignored), rendered by the mermaid.ink web service, so it needs network access.
- **Langfuse (optional):** I use a self-hosted Langfuse (in `langfuse/`) for tracing and evaluation while developing. It's turned on only when its keys are set in `.env`, it's not in `requirements.txt` or the image, and the application never needs it.

## How I worked with AI tools

I built this with **Claude Code** (Claude Opus 5.5) as a pair programmer, on a plan-first workflow:
- **Plan before code.** The design was written and revised in [`docs/PLAN.md`](docs/PLAN.md) before implementation. A senior engineer's review cut the first, three-lane design down to the current one.
- **Explicit phases.** Each phase in [`docs/phases.md`](docs/phases.md) got explicit sub-tasks (signatures, rules, expected test values) and open decisions, each with a recommendation and an alternative. I approved or changed every one before any code was written. That file records each decision, review finding and result.
- **AvivOps, the same way.** The service started with an assessment and an architecture proposal (decisions D1–D13, later D14–D25), then one plan per milestone (M0–M10 in [`docs/avivops/phase-1/`](docs/avivops/phase-1/README.md), M11–M17 for Terraform and Helm in [`docs/avivops/phase-2/`](docs/avivops/phase-2/README.md)), each approved before any code, with one branch and one PR per milestone. Every paid or cloud step was confirmed first and recorded with its result and cost.
- **Standing rules** for the assistant are in [`CLAUDE.md`](CLAUDE.md) and [`AGENTS.md`](AGENTS.md): no new graph nodes without a plan change, no paid API calls in tests, and never claiming that untested behaviour works.
- **Validating the output.** After each phase, review agents (code review and simplification) checked the work, and I chose which findings to apply. Deliberately broken code (fault injection) confirmed the tests catch real bugs. Small experiments checked library and provider behaviour before the code relied on it: LangGraph's error-handler semantics (offline), Jev's response format and Anthropic's error types (on the real APIs).

### What I already knew, and what was new

Before this project, I had a basic conceptual understanding of LangChain and LangGraph, but very limited practical experience with them. While building it, I got to know their capabilities in much greater depth.

One of the most valuable things I learned was how to trace the workflow at the level of individual nodes: following exactly what happens at each stage, and how the whole workflow progresses. I found this especially useful for debugging, and for understanding the system.
