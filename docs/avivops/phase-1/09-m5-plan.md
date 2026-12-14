# 09 — M5 plan (Step B): containerisation

> Written 2026-12-14 · **Status: approved 2026-12-14, with decisions 1–10 as proposed. M5.0–M5.6 ✅ 2026-12-14. M5 complete.**
> Branch: `avivops/m5-container` (from `main` at `ca606f7`).

## Goal
A small, secure, reproducible container image that runs the AvivOps service exactly as M4 does on the laptop, and passes the same local end-to-end check through smee.io.

The image: multi-stage, built with uv (`uv sync --frozen --no-dev`), slim Python 3.12 runtime, a non-root numeric user, runs with a read-only root filesystem, listens on `$PORT`, holds **no secrets** (all configuration arrives at run time; the GitHub App private key is a mounted file read through `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH`).

Deliverables: `src/avivops/__main__.py` (entrypoint), `.dockerignore`, `Dockerfile`, offline tests for the entrypoint and the ignore rules, recorded container checks (offline and live), docs updated.

## Subtasks (in order)

| # | Subtask | Purpose | Files | Depends on |
|---|---|---|---|---|
| **M5.0** | Commit this plan. | Record the approved plan, as in M2–M4 | `09-m5-plan.md` | your approval |
| **M5.1** | **Entrypoint.** `python -m avivops` reads `PORT` (default **8080**, must be 1–65535; a bad value exits with a message naming `PORT`, not echoing the value), binds `0.0.0.0` and calls `uvicorn.run("avivops.app:app", …)`. Everything else stays where it is: settings, fail-fast checks and the drain remain in the app's lifespan. Local runs keep working as before (`uv run … uvicorn avivops.app:app`). | The container needs a `PORT`-driven start; Uvicorn's CLI doesn't read `PORT`. Exec-form, no shell: SIGTERM reaches Python (PID 1) directly, so the graceful drain runs | `src/avivops/__main__.py`, `tests/avivops/test_main.py` | — |
| **M5.2** | **`.dockerignore`**, allowlist style: ignore everything (`*`), then re-include only `pyproject.toml`, `uv.lock`, `README.md` (the build backend reads it, `readme =`), `src/`; then re-exclude `**/__pycache__`, `**/*.py[oc]`, and — explicitly, even though the allowlist already drops them — `.env`, `.env.*`, `**/*.pem`, `**/*.key`, `langfuse/`, `.venv`, `.git`. A small test parses the file and checks those exclusions are present and come after the re-includes (last match wins). | Nothing outside the four inputs ever reaches the Docker daemon, so a new secret file can't leak into a build context by accident. Comes **before** the Dockerfile so the very first build is already filtered | `.dockerignore`, `tests/avivops/test_dockerignore.py` | — |
| **M5.3** | **`Dockerfile`**, two stages. *Builder:* `python:3.12-slim-trixie` + the `uv` binary copied from `ghcr.io/astral-sh/uv:0.13.6` (your local uv version); `UV_COMPILE_BYTECODE=1`, `UV_LINK_MODE=copy`, `UV_PYTHON_DOWNLOADS=0`; layer 1 `uv sync --frozen --no-dev --no-install-project --no-editable` with `pyproject.toml`/`uv.lock` bind-mounted (dependency layer cached independently of code), layer 2 copies `README.md` + `src/` and runs `uv sync --frozen --no-dev --no-editable` (the project installed as a wheel into `/app/.venv`). *Runtime:* same base image; creates user/group `avivops` with UID/GID **10001**, no home-dir writes needed; copies only `/app/.venv` (root-owned, not writable by the app user); `ENV PATH=/app/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080`; `USER 10001:10001`; `EXPOSE 8080`; `CMD ["python", "-m", "avivops"]`. OCI labels (source, title) only. No `ENV`/`ARG` holds a secret. | The image itself (D7) | `Dockerfile` | M5.1, M5.2 |
| **M5.4** | **Offline container checks** (free, no real secrets): run the image with `--read-only --cap-drop ALL --security-opt no-new-privileges`, a throwaway RSA key generated in the scratchpad and dummy values. Check: non-root (`id`), `/healthz` → 200, unsigned webhook → 401, the bundled context files are present in the installed package, `docker stop` → lifespan drain logged and exit 0, a missing variable → exits non-zero with the variable's name. Secrets audit: `docker history --no-trunc`, `docker image inspect` (Env, Labels, User), and a scan of the image filesystem (`docker export`) for `.env`, `*.pem`, `sk-ant`, `BEGIN … PRIVATE KEY`, `ghs_`. Note the image size. Also build once for `linux/amd64` (GKE's default node architecture) to prove it builds there. Results recorded in this file. | Proves the acceptance criteria that don't need GitHub or Anthropic | `09-m5-plan.md` (results) | M5.3 |
| **M5.5** | **Live smoke test through smee** (a few cents): the container with your real configuration (below), `smee-client` forwarding to it, a new tiny PR in `avivamidor1/avivops-sandbox` (branch `m5-container-e2e`, one docs file). Steps: (a) PR opened → one AvivOps comment, outcome `full`; (b) one push → the same comment updated to the new SHA; (c) close + reopen the same commit → `skipped: already_reviewed`, no LLM call; (d) close the PR; `docker stop -t 100` → drain, `dropped: 0`. Logs grepped for secrets/PR text as in M4.4. Results recorded here. | The roadmap's "container passes the local E2E" | `09-m5-plan.md` (results) | M5.4; you confirm the App webhook still points at the smee URL |
| **M5.6** | **Docs.** README status, roadmap M5 ✅ with as-built notes, architecture §5 (entrypoint), `.env.example` and checklist §smee with the container run command; limitations carried to M6. | Docs match what was built | `README.md` (phase-1), `03-roadmap.md`, `02-architecture.md`, `04-external-setup-checklist.md`, `.env.example` | M5.5 |

After each subtask: `uv run pytest` and `uv run ruff check src/avivops tests/avivops` (the project-wide ruff rule set is M8.1), one commit, a short report, then I wait for your "continue".

## How the container gets its configuration (M5.4, M5.5)

Nothing is baked in. At run time:

| Value | How it reaches the container |
|---|---|
| `AVIVOPS_WEBHOOK_SECRET`, `AVIVOPS_ALLOWED_ACCOUNT_IDS`, `AVIVOPS_GITHUB_APP_CLIENT_ID`, `ANTHROPIC_API_KEY` | Passed **by name** (`-e NAME`, value taken from the shell that loaded `.env`), an **allowlist**: `--env-file .env` is not used, because it would also pass `JEV_API_KEY` (D13, M4 limitation) and the Langfuse keys |
| GitHub App private key | `~/.avivops/github-app.pem` bind-mounted **read-only** at `/run/secrets/avivops/github-app.pem`; `-e AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH=/run/secrets/avivops/github-app.pem` (the `.env` value `~/…` would expand inside the container to the wrong home) |
| `PORT` | Image default 8080; published on `127.0.0.1:8010` only (`-p 127.0.0.1:8010:8080`) |

Sketch (final form recorded in M5.5 and in the checklist):

```bash
set -a; . ./.env; set +a
docker run --rm --name avivops --read-only --cap-drop ALL --security-opt no-new-privileges \
  -p 127.0.0.1:8010:8080 \
  -v ~/.avivops/github-app.pem:/run/secrets/avivops/github-app.pem:ro \
  -e AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH=/run/secrets/avivops/github-app.pem \
  -e AVIVOPS_WEBHOOK_SECRET -e AVIVOPS_ALLOWED_ACCOUNT_IDS -e AVIVOPS_GITHUB_APP_CLIENT_ID \
  -e ANTHROPIC_API_KEY \
  avivops:dev
```

The run-time check that `JEV_API_KEY` and `LANGFUSE_*` are absent lists the container's variable **names** only (`docker inspect`, values cut off), so no value is ever printed.

## Decisions to approve

1. **Entrypoint in Python (`python -m avivops`) rather than `sh -c "uvicorn … --port $PORT"`.** No shell in the start path, signals go straight to Uvicorn, and `PORT` validation is unit-tested. Cost: one ~30-line module.
2. **Default `PORT` 8080** (the common container default; GKE manifests in M6 will use it). Local non-container runs are unchanged.
3. **`.dockerignore` as an allowlist** plus the explicit denylist lines you listed. Alternative: denylist only — shorter, but any new untracked file (a key, a dump) would enter the build context.
4. **Non-editable install, runtime holds only `/app/.venv`** (no `src/`, tests, docs, `uv` binary or build tools in the final image).
5. **Base images pinned by tag** (`python:3.12-slim-trixie`, `ghcr.io/astral-sh/uv:0.13.6`). Pinning by digest is more reproducible but needs an update process; I propose adding digests with automated update PRs in M8.
6. **UID/GID 10001, numeric `USER`**, so Kubernetes' `runAsNonRoot` can verify it in M6; the venv is root-owned, so the app can't modify its own code.
7. **No Docker `HEALTHCHECK`**: Kubernetes ignores it; readiness/liveness probes on `/healthz` come in M6.
8. **No tmpfs unless needed.** The service writes nothing to disk (architecture §6). If M5.4 finds a library that needs `/tmp`, I'll add `--tmpfs /tmp` and note an `emptyDir` for M6 rather than relax `--read-only`.
9. **Container checks are documented commands, not a script.** The M8 deploy workflow will automate a container smoke test; writing a script now would anticipate its shape.
10. **Live smoke on a new sandbox PR** (`m5-container-e2e`, PR #3), created and pushed by me with `gh`/`git` in `avivamidor1/avivops-sandbox`, closed at the end. PR #2 stays closed.

## Acceptance criteria
- `docker build` succeeds from a clean checkout (arm64 locally; `linux/amd64` also builds).
- The container runs as UID 10001 (non-root), with `--read-only`, all capabilities dropped and `no-new-privileges`.
- `GET /healthz` → 200; an unsigned `POST /webhooks/github` → 401; a missing required variable → non-zero exit naming it.
- `docker stop` → the lifespan drain runs and the process exits cleanly (SIGTERM reaches Uvicorn).
- No secret inside the image: `docker history --no-trunc` and `docker image inspect` show no secret values; the image filesystem holds no `.env`, `*.pem` or key material; the build context contains only `pyproject.toml`, `uv.lock`, `README.md`, `src/`.
- The live smee check (M5.5 a–d) passes against the container; `JEV_API_KEY` is not in the container's environment.
- Image size recorded.
- `uv run pytest` passes (626 + the new tests), offline; `ruff check src/avivops tests/avivops` clean.

## How we'll verify
- **Offline:** pytest (entrypoint `PORT` handling with Uvicorn stubbed out; `.dockerignore` rules), ruff.
- **Container, free:** the M5.4 command set (results table in this file).
- **Container, paid (a few cents):** M5.5, two simple-path engine runs (M4.4 measured ~$0.008 each).

## Out of scope (later milestones)
Pushing to Artifact Registry and Kubernetes manifests (M6: `securityContext`, secret volume, `terminationGracePeriodSeconds` > drain timeout), CI image build and automated smoke test (M8), digest pinning and base-image updates (M8), JSON formatting of Uvicorn's own access/error logs (M6/M10 if Cloud Logging needs it).

## Risks
- **Package data:** the engine reads `default_project_context.md`/`project_context.md` next to its modules. With a non-editable install they must be inside the wheel; M5.4 checks it explicitly (uv_build includes non-Python files in the module directory by default, to be confirmed).
- **Key-file permissions:** the host key is `chmod 600`; whether UID 10001 can read the bind mount depends on Docker Desktop's file sharing. If it can't, I'll stop and propose an option (e.g. `--user` matching the host UID for the local run only), not loosen the key's permissions.
- **Read-only FS surprises:** a dependency writing a cache under `$HOME` or `/tmp` (decision 8).
- **Architecture:** the Mac builds arm64; GKE Autopilot defaults to amd64. M5.4 builds amd64 once (via emulation, slower); M6/M8 build with `--platform linux/amd64`.
- **Image size:** LangChain/LangGraph + `cryptography` + `regex` on a slim base; I expect roughly 300–400 MB uncompressed, to be measured.

---

## Offline container checks (M5.4 — 2026-12-14)

Image `avivops:dev` built from `14d2c4f` on the Mac (arm64). Run with `--read-only --cap-drop ALL --security-opt no-new-privileges`, a throwaway 2048-bit RSA key (`chmod 600`, generated in a scratch directory, bind-mounted read-only at `/run/secrets/avivops/github-app.pem`) and dummy values. No GitHub or Anthropic call was made.

| Check | Result |
|---|---|
| User | `uid=10001 gid=10001`; image `User` = `10001:10001` ✅ |
| Read-only root FS | writes to `/app` and `/tmp` fail (`Read-only file system`); the service starts and serves without any tmpfs (decision 8: none needed) ✅ |
| Startup | `worker queue started` (2 workers), `service starting`, Uvicorn on `0.0.0.0:8080` ✅ |
| `GET /healthz` | 200 `{"status":"ok"}` ✅ |
| Unsigned `POST /webhooks/github` | 401, logged `missing_signature` ✅ |
| `docker stop -t 100` | SIGTERM reached Uvicorn (PID 1): `service stopping` → `worker queue stopped`, `dropped: 0` → exit 0, in ~1 s ✅ |
| Missing `AVIVOPS_WEBHOOK_SECRET` / `ANTHROPIC_API_KEY` | startup fails naming the variable, exit code 3 (Uvicorn's startup-failure code) ✅ |
| `PORT=99999` | `avivops: PORT must be a whole number from 1 to 65535`, exit 2 ✅ |
| Package data | `default_project_context.md` and `project_context.md` present in `site-packages/agent_workflow/` (non-editable install keeps them) ✅ |
| Runtime contents | `/app` holds only `.venv` (131 MB); no `src/`, no `uv`, no dev group (`langfuse`, `pytest` absent) ✅ |
| Key-file permissions (risk) | the `600` key bind-mounted from macOS was readable by UID 10001 under Docker Desktop; on GKE the secret volume's mode is set in M6 ✅ |
| Container environment | names only: the five configured variables, the image's own (`PATH`, `PORT`, `PYTHON*`, `LANG`, `GPG_KEY`); no `JEV_API_KEY`, no `LANGFUSE_*` ✅ |

**Secrets audit**

- `docker history --no-trunc`: only base-image steps, the user creation, the venv copy, `ENV PATH/PYTHONDONTWRITEBYTECODE/PYTHONUNBUFFERED/PORT`, `USER`, `EXPOSE`, `CMD`; nothing secret-shaped. `GPG_KEY` is the official Python image's public release-signing key fingerprint.
- `docker image inspect`: `Env` as above, `User` `10001:10001`, labels title/description/source only.
- Image filesystem (`docker export`): no `.env*` or `*.key` file; every `*.pem` is a public CA certificate (`/etc/ssl/certs`, `certifi/cacert.pem`); the only `PRIVATE KEY` header string is a constant in `cryptography`'s SSH key parser; no `sk-ant-…`/`ghs_…`/`ghp_…` token pattern. The real values from the local `.env` (webhook secret, Anthropic key, Langfuse secret key) and a line of the real App private key were searched for in the whole filesystem without printing them: **0 files** each.

**Size:** `avivops:dev` 375 MB on disk (75 MB compressed); `linux/amd64` 353 MB.

**amd64:** `docker buildx build --platform linux/amd64` succeeds (17 s, with the dependency layer cached); under emulation the image imports the service as UID 10001 on `x86_64` with the context files present.

Observed, not changed: Uvicorn's own lines (`INFO: Started server process`, access log, the startup traceback) are plain text, not JSON; the service's own logs are JSON. The startup traceback shows file/line frames and the `SettingsError` message, which names variables only. JSON formatting for Uvicorn's lines stays out of scope (M6/M10).

---

## Live container E2E (M5.5 — 2026-12-14)

Container `avivops:dev` (built from `14d2c4f`) on `127.0.0.1:8080`, with `--read-only --cap-drop ALL --security-opt no-new-privileges`; configuration passed by name only (`AVIVOPS_WEBHOOK_SECRET`, `AVIVOPS_ALLOWED_ACCOUNT_IDS`, `AVIVOPS_GITHUB_APP_CLIENT_ID`, `ANTHROPIC_API_KEY`), the real App key bind-mounted read-only at `/run/secrets/avivops/github-app.pem`. The container's environment held no `JEV_API_KEY` or `LANGFUSE_*` (names checked). Webhooks forwarded by your `smee-client` to `http://127.0.0.1:8080/webhooks/github`. Test PR: [avivamidor1/avivops-sandbox#3](https://github.com/avivamidor1/avivops-sandbox/pull/3), one docs file (`docs/m5-container-note.md`), branch `m5-container-e2e`.

Command used (from the repository root; `.env` is loaded into a subshell, never passed as a file):

```bash
bash -c '
set -a; . ./.env; set +a
KEY="${AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH/#\~/$HOME}"
docker run -d --name avivops-m5-e2e --read-only --cap-drop ALL --security-opt no-new-privileges \
  -p 127.0.0.1:8080:8080 \
  -v "$KEY":/run/secrets/avivops/github-app.pem:ro \
  -e AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH=/run/secrets/avivops/github-app.pem \
  -e AVIVOPS_WEBHOOK_SECRET -e AVIVOPS_ALLOWED_ACCOUNT_IDS -e AVIVOPS_GITHUB_APP_CLIENT_ID \
  -e ANTHROPIC_API_KEY \
  avivops:dev'
```

| Step | What happened | Result |
|---|---|---|
| a | PR opened (`73c3155`) | installation token created; `full`, risk low, 9.5 s; one comment by `avivops-review-bot[bot]`, marker `sha=73c3155…` ✅ |
| b | One push (`f50e8b8`) | `full`, risk low, 7.6 s; the **same** comment (same ID) updated, marker = new SHA ✅ |
| c | Close + reopen (same commit) | `closed` → `ignored: unsupported_action`; `reopened` → `skipped: already_reviewed`, 0.85 s, no LLM call; still one comment ✅ |
| d | PR closed; `docker stop -t 100` | `closed` ignored; `service stopping` → `worker queue stopped`, `dropped: 0`; exit 0 in ~1 s ✅ |

- **Context provenance** in the comment: "AGENTS.md, file tree, README.md. No core paths are defined" (from the base commit), as in M4.4.
- **Cost:** two simple-path engine runs (M4.4 measured ~$0.008 per run).
- **Logs:** no WARNING or ERROR lines. The full container log was searched for the PR's file text, `ghs_`/`ghu_`, `BEGIN RSA`, `PRIVATE KEY`, `sk-ant`, `Bearer`, and for the real webhook secret and Anthropic key values (without printing them): **0 matches** each.
- The sandbox branch `m5-container-e2e` is left in place, PR #3 closed (as with M4's `m4-e2e`).

---

## Implementation notes and limitations carried forward (M5.6 — 2026-12-14)

As built, the plan above held without changes; the details:

- **Files:** `src/avivops/__main__.py`, `.dockerignore`, `Dockerfile`; tests `tests/avivops/test_main.py` (PORT handling, Uvicorn stubbed) and `tests/avivops/test_dockerignore.py`. No new dependencies. 645 offline tests pass; `ruff check src/avivops tests/avivops` clean.
- **Build:** `docker build -t avivops:dev .` from the repository root; the build context is 35 files (checked with a decoy `.pem` in `src/`, which was excluded).
- **Decision 8:** no tmpfs was needed; the service runs on a fully read-only root filesystem.
- **Risk "key-file permissions":** didn't occur under Docker Desktop (a `600` key was readable by UID 10001).

Carried into M6 and later:
- **Architecture:** GKE Autopilot runs `linux/amd64` by default; build and push with `--platform linux/amd64` (verified to build in M5.4).
- **Kubernetes manifest (M6):** `securityContext` with `runAsNonRoot: true`, `runAsUser/runAsGroup: 10001`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`; the App key as a secret **file** at the path in `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH` (readable by UID/GID 10001, e.g. via `fsGroup`); `containerPort: 8080`; `terminationGracePeriodSeconds` above `AVIVOPS_DRAIN_TIMEOUT_S` (90 s), from M4. `JEV_API_KEY` and Langfuse keys must not be set (D13).
- **Logs:** Uvicorn's own lines (startup, access log, startup traceback) are plain text; Cloud Logging will store them as text entries. JSON formatting for them, and quieting `/healthz` probe access lines, are left to M6/M10.
- **Base images:** pinned by tag only; digest pinning with automated updates in M8.
- **Container smoke test** is manual (commands in this file); M8 automates it.
