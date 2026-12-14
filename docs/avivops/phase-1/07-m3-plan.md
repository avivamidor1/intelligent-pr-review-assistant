# 07 — M3 plan (Step B): GitHub App & GitHub client

> Written 2026-12-14 · **Status: approved 2026-12-14; M3.1–M3.5 ✅ 2026-12-14. M3 complete.** Implementation notes at the end.
> Branch: `avivops/m3-github-client` (from `main` at `151c503`).

## Goal
AvivOps can authenticate **as the App** (a short-lived RS256 JWT) and **as an installation** (an installation access token), and call the few GitHub REST endpoints the review job needs, with timeouts, bounded retries and rate-limit handling. All of it is tested offline with `httpx.MockTransport`. A local **dry-run** command then proves it against your real test repository: it fetches a real PR and prints the engine input (`PRInput`), with **no LLM call and no comment**.

Nothing is wired into the webhook service yet: the job that uses the client (`review_job.py`) and the worker threads are M4.

Deliverables: `src/avivops/github_auth.py`, `src/avivops/github_client.py`, `src/avivops/dry_run.py`, GitHub App settings in `settings.py`, offline tests, one successful manual dry-run.

## What the job will call (and M3 builds)

| Call | Endpoint | Used for | M4 step |
|---|---|---|---|
| App JWT → installation token | `POST /app/installations/{id}/access_tokens` | Everything below | token |
| Get PR | `GET /repos/{o}/{r}/pulls/{n}` | Title, body, author, base/head SHA, state, draft | PR, stale/closed checks |
| List PR files | `GET /repos/{o}/{r}/pulls/{n}/files` (paged, `Link` header, ≤ 3,000 files) | Diffs → adapter (M1.4) | files |
| Get tree at base SHA | `GET /repos/{o}/{r}/git/trees/{sha}?recursive=1` | Which context files exist + the file tree (D6 Option B, M1.3) | context |
| Get file text at ref | `GET /repos/{o}/{r}/contents/{path}?ref=…` (raw) | Context files from the **base** ref; 404 → `None`; size cap | context |
| List PR comments | `GET /repos/{o}/{r}/issues/{n}/comments` (paged) | Find our own marker comment | upsert |
| Create / update comment | `POST …/issues/{n}/comments` · `PATCH …/issues/comments/{id}` | Post or update the review | upsert |

**One addition to the roadmap's M3.3 list:** the Git Trees call. The roadmap doesn't name it, but the D6 Option B decision (05-m1-plan.md) relies on "one Git Trees call" to know which context files exist and to show the top of the file tree, and M1.3's `files_to_fetch(tree_paths)` takes its result. It's read-only and in the same permission (*Contents: Read*).

## Subtasks (in order)

| # | Subtask | Purpose | Files | Depends on |
|---|---|---|---|---|
| **M3.1** | *(you, external)* Create the test repo, webhook secret, GitHub App, private key; install the App on the test repo; fill your `.env`. Items listed [below](#external-items-you-must-finish-before-the-dry-run-m34). | A real App and installation to test against | — (GitHub, your `.env`) | — (can run in parallel with M3.2–M3.3) |
| **M3.2** | **App settings + App auth.** Add `PyJWT[crypto]` ([below](#new-dependency-pyjwtcrypto-m32)). In `settings.py`: a separate `GitHubAppSettings` model + `load_github_app_settings(env)` (client ID, private-key path; the key file is read and parsed at load, fail fast). `github_auth.py`: `make_app_jwt()` (RS256, `iat` = now − 60 s, `exp` = now + 9 min, `iss` = client ID) and `InstallationTokenProvider` (token exchange, in-memory cache keyed by installation + repository, refresh when < 5 min left, thread-safe, `invalidate()` for a 401). Injectable clock and HTTP client. | Who AvivOps is on GitHub, and short-lived repo-scoped tokens | `pyproject.toml`, `uv.lock`, `settings.py`, `src/avivops/github_auth.py`, `tests/avivops/test_settings.py`, `tests/avivops/test_github_auth.py` | M3.2 needs nothing external (tests generate a throwaway RSA key at run time) |
| **M3.3a** | **Request layer** in `github_client.py`: one `_request()` used by every call. Base URL `https://api.github.com`; headers `Accept: application/vnd.github+json`, `X-GitHub-Api-Version` (current version, checked against GitHub's docs in Step C), `User-Agent: AvivOps`; `Authorization: Bearer <installation token>`; per-phase timeouts; retry policy and error types ([below](#retries-rate-limits-and-errors-m33a)); one 401 → invalidate the token and retry once; `Link`-header pagination helper with a page cap; metadata-only logging. | Every call behaves the same under failure; nothing secret leaks | `src/avivops/github_client.py`, `src/avivops/logging.py` (a few new log fields), `tests/avivops/test_github_client.py` | M3.2 |
| **M3.3b** | **Endpoints**: `get_pull`, `list_pull_files` (all pages, ≤ 3,000 files), `get_tree_paths` (paths + `truncated` flag), `get_file_text` (404 → `None`, raw media type, read as a stream up to a byte cap, UTF-8 with replacement), `list_issue_comments`, `create_issue_comment`, `update_issue_comment`. Returns parsed JSON for the PR/files (the adapter already validates those shapes) and small typed results elsewhere. | The exact calls M4's job needs | `github_client.py`, `tests/avivops/test_github_client.py` (reuses the recorded `fixtures/github/*` PRs from M1.4) | M3.3a |
| **M3.4** | **Dry-run command**: `uv run python -m avivops.dry_run --installation-id N --repo owner/name --pr N [--context]`. Loads `.env` (python-dotenv, already a dependency) and `GitHubAppSettings`, gets a token, fetches PR + files, runs the M1.4 adapter and prints the `PRInput` JSON to stdout; a short summary (file count, adapter notes, token expiry time but never the token) to stderr. With `--context`: fetches the tree and context files from the base SHA and prints the M1.3 provenance line and the context size. No LLM, no comment, no writes. Offline tests drive it with a fake GitHub; then **one manual run against your test repo** (free). | Proves auth + client + adapter against real GitHub before M4 adds the LLM | `src/avivops/dry_run.py`, `tests/avivops/test_dry_run.py`, `.env.example` (new variables, no values) | M3.3b; **M3.1 for the manual run** |
| **M3.5** | **Docs**: implementation notes here, roadmap tracker (M3 ✅), README status, checklist G7 (final variable names), 02-architecture §5 if a file moved. | Docs match the code | `docs/avivops/phase-1/*` | M3.2–M3.4 |

Each subtask: Step C explanation → your OK → code + tests → `uv run pytest` + `uv run ruff check src/avivops tests/avivops` → one commit. The plan itself is committed first, as in M2.

## Settings (M3.2)

| Variable | Required | Validation |
|---|---|---|
| `AVIVOPS_GITHUB_APP_CLIENT_ID` | yes, where GitHub is called | the App's client ID (`Iv23li…`, on the App's settings page), `[A-Za-z0-9._-]`, ≤ 100 characters *(not secret)* |
| `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH` | yes, where GitHub is called | `~` expanded; the file must exist, be readable and hold a PEM **RSA private key** (parsed at load, so a wrong file fails at startup, not at the first webhook) |

Decisions to approve:
- **Client ID, not App ID** *(changed in Step C of M3.2, 2026-12-14)*: GitHub's JWT docs accept either as `iss` and say "Use of the client ID is recommended." The plan first used the App ID.
- **Names** follow M2's `AVIVOPS_` prefix. Checklist G7 suggested `GITHUB_APP_ID` / `GITHUB_APP_PRIVATE_KEY_PATH` and said "names final in M3"; I'll update G7.
- **A path, not the key itself in an env var.** In GKE (M6) the Secret Manager add-on mounts the key as a file, so a path works the same locally and in the cloud, and the key never sits in the process environment (where `/proc/<pid>/environ` or a crash dump could expose it).
- **Separate model, not new fields on `Settings`.** The M2 service doesn't call GitHub yet; making these required now would break `uvicorn avivops.app:app` for nothing. M4 will make the service load them at startup (fail fast), when the worker needs them.
- The key is held as `SecretStr` (never in a `repr`, a log or an error), and errors name the variable, never the path's content.

## New dependency: `PyJWT[crypto]` (M3.2)

- **What:** `PyJWT` creates and signs JSON Web Tokens. GitHub requires the App to prove its identity with a JWT signed **RS256** (RSA + SHA-256) with the App's private key, valid at most 10 minutes. That JWT is used only to request installation tokens.
- **Why the `[crypto]` extra:** plain PyJWT does HMAC algorithms only; RS256 needs the **`cryptography`** package, which the extra installs. `cryptography` also brings `cffi` (and `pycparser`), its C-binding layer. None of the three is in `uv.lock` today, so this adds **4 packages** (pyjwt, cryptography, cffi, pycparser). `cryptography` ships prebuilt wheels for macOS and Linux, so nothing compiles locally or in the M5 image.
- **Why not write it ourselves:** a JWT is three base64url parts, but the RS256 signature needs an RSA implementation; `cryptography` is the standard one in Python and is maintained by the PyCA. Hand-rolling either is a security risk with no benefit.
- **Why not a GitHub SDK** (`githubkit`, `PyGithub`): decided in D12. `httpx` is already here and mocked in tests; the surface is 8 calls.
- I'll check the current PyJWT version and its `jwt.encode` API against up-to-date docs before writing M3.2.

## Installation tokens (M3.2)

- **Scoped to one repository.** The token request names the job's repository (`repository_ids`), so a token minted for a review of repo A can't touch repo B, even if both are in the same installation. Permissions stay those of the App (Pull requests R/W, Contents R, Metadata R). Cache key = (installation ID, repository ID). *Alternative:* one token per installation (fewer token requests, broader tokens). I recommend the scoped one; it costs one extra request per repository per hour.
- **Cache:** in memory only (D4), refreshed when less than 5 minutes remain (tokens live 1 hour), so a token never expires in the middle of a job. A lock makes it safe for M4's worker threads.
- **A 401 from GitHub** (token revoked, App reinstalled) → the client invalidates that cache entry and retries the call once with a fresh token; a second 401 fails the call.
- **Never logged:** the JWT, the token and the key. Token objects hide their value in `repr`. A test runs a full flow with log capture and asserts that none of the three appear.

## Retries, rate limits and errors (M3.3a)

| Response | Behaviour |
|---|---|
| 2xx | return |
| 404 | `GitHubNotFound` (callers decide: `get_file_text` → `None`; M4 drops the job) |
| 401 | invalidate token, retry once (above) |
| 429, or 403 with `x-ratelimit-remaining: 0` or a "secondary rate limit" message | wait for `Retry-After` (seconds), else until `x-ratelimit-reset`, else exponential backoff; retry |
| 500, 502, 503, 504 | exponential backoff with jitter (1 s, 2 s, 4 s); retry |
| connect error / timeout | same as 5xx |
| other 4xx | `GitHubAPIError` at once (a retry can't fix it) |

- **Bounded:** at most 4 attempts per call, and never a single wait longer than 60 s. If GitHub asks for a longer wait (a primary rate limit resetting in 40 minutes), the call fails at once with `GitHubRateLimited` instead of blocking a worker; M4 logs it, and the next push retries. M4's job timeout (10 min) bounds the whole job on top.
- **Creating a comment is not retried after a 5xx or a read timeout**, because GitHub may have created it already, and a retry would post a duplicate. It is retried after a connection error or a rate limit (the request surely wasn't processed). Updating a comment (`PATCH`) and every read are safe to repeat and follow the table. M4's upsert (find our marker comment, then create or update) repairs a lost create on the next push.
- **Errors carry** method, path, status and GitHub's `x-github-request-id` (useful when asking GitHub support), **never** request headers or the response body.
- **Timeouts:** `httpx.Timeout` per phase (connect 5 s, read 30 s), centralised as constants at the top of `github_client.py` like M1.3's budgets. A transport and a `sleep` function are injectable, so tests run instantly and never touch the network.
- **Logging:** one DEBUG line per attempt and one WARNING per retry, with `method`, `path`, `status`, `attempt`, `github_request_id`, `wait_s`, `duration_ms` (added to `LOG_FIELDS`). Paths hold repo names, PR numbers and file paths; that's metadata, as D11 allows.

## External items you must finish before the dry-run (M3.4)

From [04-external-setup-checklist.md](04-external-setup-checklist.md). M3.2 and M3.3 are offline and don't need any of them, so you can do these while I code.

| # | Item | Needed for the dry-run? |
|---|---|---|
| **G1** | Test repository (e.g. `avivops-sandbox`) with a README and a small Python file. **Also open one small PR in it** (a branch with a few changed lines), so the dry-run has something to fetch. Adding an `AGENTS.md` or `.avivops/context.md` on `main` lets `--context` show it being found. | **Yes** |
| **G2** | Webhook secret file (`openssl rand -hex 32 > ~/.avivops/webhook_secret`, `chmod 600`) | Indirectly: the App form (G4b) asks for it when the webhook is active |
| **G4** (a–f) | Register the App: permissions *Pull requests R/W, Contents R, Metadata R* and nothing else; event *Pull request*; installable by *Any account*; no OAuth/device flow. **Webhook URL:** GitHub requires one while "Active" is ticked. Either create the smee channel now (G3, needed in M4 anyway) and use its URL, or untick "Active" until M4. Deliveries aren't used in M3. | **Yes** |
| **G5** | Generate the private key, move it to `~/.avivops/github-app.pem`, `chmod 600` | **Yes** |
| **G6** | Install the App on the test repo only ("Only select repositories"); note the installation ID from the URL | **Yes** |
| **G7** | In `.env`: `AVIVOPS_GITHUB_APP_CLIENT_ID=…` and `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH=~/.avivops/github-app.pem` (the final names, above); from M2: `AVIVOPS_WEBHOOK_SECRET`, `AVIVOPS_ALLOWED_ACCOUNT_IDS` | **Yes** (the two `GITHUB_APP` lines) |
| **G11** | Your (and your partner's) numeric account IDs: `gh api users/<login> --jq .id` | Not for the dry-run (it doesn't check the allowlist); needed in M4 |
| G3 | smee.io channel | Only as the webhook URL for G4b (see above); otherwise M4 |

Never paste the key, the secret or a token into the chat. For the dry-run, tell me "ready" plus the installation ID, the repo name and the PR number (none of them is secret), and either you run the command or I do.

## Acceptance criteria
1. `make_app_jwt` produces a token that verifies with the matching public key, with `alg=RS256`, `iss` = client ID, `iat` = now − 60 s and `exp` ≤ now + 10 min.
2. Token cache: the first call requests a token; a second call within its lifetime doesn't; a call with < 5 min left requests a new one; another repository or installation gets its own token; `invalidate` forces a new one; concurrent callers from threads get one token request.
3. Pagination follows `Link: rel="next"` across pages and stops at the cap (3,000 files; a page cap for comments).
4. Retries: 5xx and connection errors are retried with backoff up to the limit; 429 / secondary rate limit honour `Retry-After` and `x-ratelimit-reset`; a wait over 60 s fails at once; other 4xx fail at once; create-comment isn't retried after a 5xx; tests never actually sleep.
5. 404 → `GitHubNotFound`, and `get_file_text` → `None`; a file over the byte cap is cut, not fully downloaded.
6. 401 → one retry with a fresh token, then failure.
7. Wrong or unreadable key, non-RSA key, bad client ID → settings error naming the variable only.
8. No log record or exception message contains the JWT, a token or the private key (tested with log capture).
9. **Manual:** the dry-run prints a `PRInput` that validates, for a real PR in your test repository (and the context provenance with `--context`).
10. `uv run pytest` passes (351 existing + new); `uv run ruff check src/avivops tests/avivops` is clean.

## How we'll verify
- Automated, offline, **no paid calls and no network**: `httpx.MockTransport` fake GitHub serving the recorded M1.4 PRs (split into pages with `Link` headers), scripted failures (5xx, 429, secondary rate limit, 401, 404, timeouts), a fake clock and a recording `sleep`. A throwaway RSA key generated in the test session; **no key file is committed**.
- Manual (free, no LLM): one dry-run against your test repository after M3.1. I'll paste its summary into the PR, minus anything sensitive.

## Out of scope for M3 (later milestones)
The review job, worker threads, coalescing and the comment upsert logic (M4) · wiring the App settings into the service startup (M4) · webhook delivery to your laptop via smee (M4) · resolving the installation ID from a repository name (the webhook carries it; the dry-run takes it as an argument) · GitHub Enterprise Server base URLs · conditional requests/ETags.

## Risks
- **Clock drift:** a laptop or pod clock ahead of GitHub's makes `iat` look like the future; `iat − 60 s` and `exp` at 9 rather than 10 minutes absorb it.
- **Recursive trees on huge repositories** are returned truncated by GitHub (`truncated: true`); the client returns the flag, and M1.3 only needs the top two levels and a handful of known file names, so a truncated tree still mostly works. A repository so large that its root files fall outside the truncated tree is a known limitation, noted in the comment's provenance.
- **Secondary rate-limit detection** relies on GitHub's documented headers and message; I'll check the current docs in Step C.
- **Fixtures for errors are hand-built** from GitHub's documented responses; the manual dry-run checks the happy path for real.

---

## Implementation notes (M3.2–M3.4 — 2026-12-14)

What was built differs from the plan above in these details, each approved in its Step C:

- **JWT issuer = client ID** (M3.2). GitHub's JWT docs accept the App ID or the client ID and recommend the client ID. Variables: `AVIVOPS_GITHUB_APP_CLIENT_ID`, `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH` (checklist G7 and `.env.example` updated). The key file must be an unencrypted PEM RSA key of at least 2,048 bits and at most 64 KiB; it's loaded once (`PrivateKey`, redacted `repr`).
- **Versions:** `pyjwt` 2.15.1 with `cryptography` 51.0.1 (+ `cffi`, `pycparser`). REST API version header `2026-03-10` (GitHub's current; without it GitHub uses 2022-11-28). GitHub is rolling out a longer installation-token format since April 2026, so nothing assumes a token's length or prefix.
- **New module `github_http.py`** (M3.3a): the shared transport (headers, timeouts, redirects, host check, `send()` with the retry policy, typed errors). It exists so `github_auth.py` and `github_client.py` can both use the retry layer without importing each other. Errors: `GitHubError` → `GitHubNotFound`, `GitHubUnauthorized`, `GitHubRateLimited` (`retry_after_s`), `GitHubUnavailable`, `GitHubAPIError`; `GitHubAuthError` is a `GitHubError` too.
- **Rate limits, per GitHub's docs:** `retry-after`, else `x-ratelimit-reset` when `x-ratelimit-remaining: 0`, else (a secondary limit without headers) **60 s**, doubling per hit, so a second hit in one call exceeds the 60 s cap and fails. A 403 counts as a rate limit only with one of those headers or the "secondary rate limit" message; other 403s fail at once.
- **Redirects are followed** (GitHub treats 301/302/307 as normal); httpx drops `Authorization` on a cross-host redirect (tested). **Requests go only to `https://api.github.com`**, also when the URL comes from a `Link` header.
- **Tree lookup = 2 calls** (M3.3b): GitHub documents `tree_sha` as a tree SHA or a ref name, not a commit SHA, so the client reads the base commit's tree SHA first. `recursive` is sent as `1` (any value enables it, even `false`).
- **`send(stream=True)`** (M3.3b): `get_file_text` reads the raw media type as a stream and stops at 64 KiB; error bodies are still read and classified.
- **`GitHubClient(http, tokens, installation_id, repository_id, repo)`**: bound to one repository by ID (token) and name (URLs). Inputs from PR data are checked before any request: relative paths without `.`/`..`/empty segments or control characters, percent-encoded per segment; hex SHAs (40 or 64); positive numbers; comment bodies 1–65,536 characters.
- **`IssueComment`** carries `app_client_id`/`app_slug` from `performed_via_github_app`, so M4 can check a marker comment was written by our App (compare with `AVIVOPS_GITHUB_APP_CLIENT_ID`). Comments are listed oldest first, up to 1,000.
- **Dry-run** (M3.4): also takes `--repo-id` (tokens are scoped by repository ID, which must be known before the first token; M4 gets it from the webhook). It checks the PR's base repository matches `--repo`/`--repo-id`. stdout = `PRInput` JSON only; summary and plain-text logs on stderr (the service's JSON logger writes to stdout, so it isn't used). Exit codes 0/2/3/4/5.
- **Live run** (2026-12-14) against `avivamidor1/avivops-sandbox` PR #1 (private repository): plain and `--context` both exit 0; `PRInput: valid`, 1 file; context from `AGENTS.md`, `README.md` and the file tree (334 characters). This confirmed the client-ID JWT, repository-scoped tokens, the commit → tree lookup and raw file reads on the real API.
- **`requirements.txt`** regenerated with `uv export` (it had missed M2's `fastapi`/`uvicorn` too). `.env.example` now lists the M2 and M3 `AVIVOPS_*` variables, without values.
- **Tests:** 537 pass (186 new in M3), all offline; a throwaway RSA key is generated per test session, no key file is committed. Lint: `ruff check src/avivops tests/avivops` is clean.

### Known limitations (carried to M4)
- Only the success path ran against real GitHub; rate limits, 401 renewal and retries are tested offline only.
- Secondary-limit detection without headers relies on GitHub's message wording ("secondary rate limit").
- A token request holds the token-cache lock through its retries (up to about a minute in the worst case); fine with a few workers.
- `InstallationTokenProvider` and the HTTP client are created per process; M4 decides their lifetime in the service (lifespan) and loads `GitHubAppSettings` at startup (fail fast).

