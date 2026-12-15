# 04 — External Setup Checklist (outside the repository)

> Everything here happens in web consoles or your terminal, not in the code. Do the items when the milestone that needs them starts — **not all now**. Each milestone plan (Step B) will walk you through its items in detail.
>
> **Secret-handling rules for every item**
> - Never paste a secret value into the chat, a commit, an issue, a PR, a YAML file or a shell command line (it lands in shell history).
> - Local development: secrets go only in `.env` (git-ignored) or files outside the repo (e.g. `~/.avivops/`), `chmod 600`.
> - Cloud: secrets go only in **Google Secret Manager**, created from a file or from stdin (`--data-file=-`, paste, then Ctrl-D).
> - CI: GitHub Actions **secrets** only for the E2E test-repo token. GCP access from CI uses Workload Identity Federation — **no key file**.
> - Values marked *(not secret)* such as an App ID may go in config/variables.

Legend — **When:** *Now* = before/at M0–M3 · *Later* = the milestone named.

---

## GitHub

| # | Action | Where | Why | Produces | Needed by | When |
|---|---|---|---|---|---|---|
| G1 | Create a **test repository**, e.g. `avivops-sandbox` (private is fine), with a README and a small Python file | github.com → New repository | Safe place for local and automated E2E tests | Repo name *(not secret)* | M3.4, M4.4, M9 | Now (M3) |
| G2 | Generate a **webhook secret** locally: `openssl rand -hex 32 > ~/.avivops/webhook_secret` | Your terminal | GitHub signs every delivery with it; we verify the signature | Webhook secret **(secret)** | M2 tests use a fake one; real one from M3 | Now (M3) |
| G3 | Create a **smee.io channel** | https://smee.io → "Start a new channel" | Forwards GitHub webhooks to your laptop during development (GitHub can't reach `localhost`) | Smee URL *(treat as semi-secret: anyone with it can read your deliveries)* | M4.4 | Done (M4) |
| G4 | **Register the GitHub App** "AvivOps" (name must be globally unique; e.g. `avivops-<yourname>`) | github.com → Settings → Developer settings → GitHub Apps → New GitHub App | The integration and onboarding mechanism (D2) | App ID, App slug, Client ID *(not secret)* | M3 | Now (M3) |
| G4a | · Homepage URL: your domain (or the repo URL for now) | same form | Required field | — | — | — |
| G4b | · **Webhook**: Active ✔; URL = `https://api.avivops.com/webhooks/github` (**since M7.5**; smee before); Secret = contents of G2 | same form | Where events go and how they're signed | — | M4, M7.5 | Done (M7) |
| G4c | · **Repository permissions**: *Pull requests: Read and write* (read PR + files, write comments); *Contents: Read-only* (read `.avivops/context.md` at base ref); *Metadata: Read-only* (mandatory, auto-selected). **Nothing else.** | same form | Least privilege | — | M3 | — |
| G4d | · **Subscribe to events**: ✔ *Pull request* only (installation events are delivered automatically) | same form | Triggers | — | M2.3 | — |
| G4e | · **Where can this GitHub App be installed?** → *Any account* (amended 2026-12-13, so your partner can install it). Cost protection = the account allowlist (G11) | same form | Partner installs; allowlist blocks everyone else | — | M2.3 | — |
| G11 | Collect the **numeric account IDs** to allow: `gh api users/<login> --jq .id` for you and your partner (and orgs, if you install on one) | Your terminal | `AVIVOPS_ALLOWED_ACCOUNT_IDS` (deny by default) | IDs *(not secret)* | M2.3, M4 | Done (M4) |
| G4f | · Leave "Callback URL", "Request user authorization (OAuth) during installation", "Device flow" **off/empty**. Optional *Setup URL*: `https://api.avivops.com/github/setup` once M7 is done | same form | We don't act as users; no login needed | — | M7 | — |
| G5 | **Generate a private key** for the App and move the downloaded `.pem` to `~/.avivops/github-app.pem` (`chmod 600`) | App settings → General → Private keys → Generate | Signs the App JWT to obtain installation tokens | Private key **(highly secret)** | M3.2 | Now (M3) |
| G6 | **Install the App** on the test repo only ("Only select repositories") | App settings → Install App | Registers the repo; produces the installation | Installation ID *(not secret; visible in the URL after install)* | M3.4 | Now (M3) |
| G7 | Note the values in your local `.env`: `AVIVOPS_GITHUB_APP_CLIENT_ID` (the App's client ID, `Iv23li…`, on its settings page), `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH=~/.avivops/github-app.pem` (final names, M3.2; see `.env.example`); from M2: `AVIVOPS_WEBHOOK_SECRET` (contents of G2) and `AVIVOPS_ALLOWED_ACCOUNT_IDS` (G11, comma-separated) | Your `.env` | Local runs | — | M3, M4 | Now (M3) |
| G8 | Create a **fine-grained personal access token** scoped to the **test repository only**: Contents R/W, Pull requests R/W; short expiry (e.g. 90 days) | Settings → Developer settings → Fine-grained tokens | Lets the E2E workflow open/close PRs in the test repo | Token **(secret)** → `production` environment secret `E2E_GITHUB_TOKEN` | M9 | **Done (M9.3)**: `avivops-e2e`, only `avivops-sandbox`, Contents + Pull requests R/W. **Expires 2027-03-15 06:14 UTC** (90 days): before then, create a new one the same way and replace the secret (`gh secret set E2E_GITHUB_TOKEN --env production … < file`); until then E2E runs fail at preflight with 401 |
| G9 | Branch protection / ruleset on `main` requiring the CI check | Repo → Settings → Rules | Prevents deploying untested code | — | M8.8 | **Done (M8.8)**: ruleset `main` (id `29530243`), active on the default branch, no bypass; requires `lint-test` and `image`, blocks force pushes and deletion; no PR/review rule |
| G10 | After M7: set App webhook URL to production; use "Redeliver" in *Advanced → Recent Deliveries* to test | App settings → Advanced | Switch from smee to cloud | — | M7.5 | Done (M7) |

Docs:
- Registering a GitHub App — https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/registering-a-github-app
- Choosing permissions — https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/choosing-permissions-for-a-github-app
- Using webhooks with GitHub Apps — https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/using-webhooks-with-github-apps
- Validating webhook deliveries — https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries
- Webhook best practices (10-second response, redelivery) — https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks
- `pull_request` event payload — https://docs.github.com/en/webhooks/webhook-events-and-payloads#pull_request
- App JWT — https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-json-web-token-jwt-for-a-github-app
- Installation access tokens — https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation
- List PR files — https://docs.github.com/en/rest/pulls/pulls#list-pull-requests-files
- Issue comments (used for PR comments) — https://docs.github.com/en/rest/issues/comments
- REST rate limits — https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api
- Fine-grained PATs — https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens

---

## Google Cloud

Assumptions: the GCP project exists and has billing enabled; you are Owner on it. **Region: `us-central1`** (decided 2026-12-13).

| # | Action | Where | Why | Produces | Needed by | When |
|---|---|---|---|---|---|---|
| C1 | Install **gcloud CLI** and the `gke-gcloud-auth-plugin` component; `gcloud auth login`; `gcloud config set project <PROJECT_ID>`; `gcloud config set compute/region <REGION>` | Your Mac | All GCP setup and `kubectl` auth (gcloud is currently **not installed**) | Local auth | M6 | Done (M6) |
| C2 | Confirm billing is linked; create a **budget with alerts** (e.g. 50/90/100%) | Console → Billing → Budgets & alerts | GKE, LB and IPs cost money even when idle; avoid surprises | — | M6 (before creating resources) | Done (M6); the ₪70 budget's alert rules re-checked by you in M10.3 |
| C3 | Enable APIs: `container`, `artifactregistry`, `secretmanager`, `compute`, `iam`, `iamcredentials`, `sts` (`*.googleapis.com`); `dns` only if using Cloud DNS | `gcloud services enable …` | Each service must be enabled per project | — | M6–M8 | Done (M6) |
| C4 | Create **Artifact Registry** Docker repo `avivops` in your region | `gcloud artifacts repositories create` | Stores container images close to the cluster | Image path `REGION-docker.pkg.dev/PROJECT/avivops/avivops` *(not secret)* | M6.2, M8 | Done (M6) |
| C5 | Create **GKE Autopilot** cluster `avivops` (regional) | `gcloud container clusters create-auto` | Runtime (D7) | Cluster name/region *(not secret)* | M6.5 | Done (M6) |
| C6 | Create secrets in **Secret Manager**: `anthropic-api-key`, `github-app-private-key` (from the `.pem` file), `github-webhook-secret` (from file). App ID can be a plain env var. | `gcloud secrets create NAME --data-file=…` | Central, audited secret storage (D9) | Secret resource names | M6.4 | Done (M6) |
| C7 | Enable the **Secret Manager add-on** on the cluster; grant the pod's Kubernetes ServiceAccount (`avivops/avivops`) `roles/secretmanager.secretAccessor` on those secrets via Workload Identity | `gcloud container clusters update … --enable-secret-manager`; `gcloud secrets add-iam-policy-binding` | Pod reads secrets with no key file | — | M6.4 | Done (M6) |
| C8 | Reserve a **global static external IP** `avivops-ip` | `gcloud compute addresses create --global` | Stable address for the DNS record and Ingress | IP address *(not secret)*: `34.117.122.90`. Free while the Ingress uses it, **$0.01/h while paused** | M7 | Done (M7) |
| C9 | **Workload Identity Federation** for GitHub Actions: pool + OIDC provider (`token.actions.githubusercontent.com`) with an attribute condition on `assertion.repository == "avivamidor1/intelligent-pr-review-assistant"`; deploy service account with `roles/artifactregistry.writer` (on the repo) and `roles/container.developer` (project) | IAM → Workload Identity Federation (or gcloud) | CI deploys without stored keys (D10) | Provider resource name, SA email *(not secret)* → committed in `deploy.yml`'s `env:` | M8.4 | **Done (M8.4)**: pool `github`, provider `github-actions` with a condition on the repository **ID** `1451926991`, `refs/heads/main`, `deploy.yml` and environment `production`; SA `github-deployer` (AR writer on `avivops`, `container.developer`, `workloadIdentityUser` for this repository only; no user-managed keys). **M9.3:** the condition also admits `e2e.yml` (same repository ID, `main`, `production`). Also the AR cleanup policy (`deploy/artifact-registry-cleanup.json`). [12-m8-plan.md](12-m8-plan.md) |
| C10 | Log-based alert policies + notification channel (email) | Console → Logging → Log-based metrics / Monitoring → Alerting | Know when jobs fail | Channel and policy IDs *(not secret)* | M10 | **Done (M10.3)**: email channel `AvivOps email` and the three policies from `deploy/monitoring/` (`gcloud monitoring policies create --policy-from-file … --notification-channels …`; the channel needs `gcloud components install beta`). No log-based metric. Fire drill passed (M10.4). IDs in [14-m10-plan.md](14-m10-plan.md) |

Docs:
- Install gcloud — https://cloud.google.com/sdk/docs/install
- kubectl auth plugin — https://cloud.google.com/kubernetes-engine/docs/how-to/cluster-access-for-kubectl
- Autopilot overview — https://cloud.google.com/kubernetes-engine/docs/concepts/autopilot-overview
- GKE pricing — https://cloud.google.com/kubernetes-engine/pricing
- Artifact Registry (Docker) — https://cloud.google.com/artifact-registry/docs/docker/store-docker-container-images
- Secret Manager add-on for GKE — https://cloud.google.com/secret-manager/docs/secret-manager-managed-csi-component
- Workload Identity for GKE — https://cloud.google.com/kubernetes-engine/docs/how-to/workload-identity
- Google-managed certificates — https://cloud.google.com/kubernetes-engine/docs/how-to/managed-certs
- Ingress configuration (health checks, FrontendConfig) — https://cloud.google.com/kubernetes-engine/docs/how-to/ingress-configuration
- Reserving a static IP — https://cloud.google.com/vpc/docs/reserve-static-external-ip-address
- Workload Identity Federation with GitHub — https://github.com/google-github-actions/auth#readme
- Budgets — https://cloud.google.com/billing/docs/how-to/budgets

---

## Domain and DNS

"Domain is being configured" — buying a domain does **not** make the app reachable. Three separate things must line up: DNS record → static IP → Ingress with a certificate for that exact hostname.

| # | Action | Where | Why | Produces | Needed by | When |
|---|---|---|---|---|---|---|
| D1 | ✅ Hostname decided: **`api.avivops.com`**. A subdomain and the apex both work with a Google-managed certificate, because each uses a plain A record to the static IP. `api.` keeps the apex free for a future website/landing page and lets the API's load balancer and certificate change independently. | — | The certificate is issued for an exact name | Hostname | M7 | Done |
| D2 | Find out **who hosts DNS** for `avivops.com`. It was registered through Google Cloud Domains, which (depending on the choice made at registration) uses a **Cloud DNS** zone in your project or the registrar's DNS (Squarespace). Check with `dig NS avivops.com +short`: `ns-cloud-*.googledomains.com` means Cloud DNS. | Console → Network services → Cloud Domains / Cloud DNS | Decides where you create the record | ✅ **Cloud DNS**, zone `avivops-com` in `aviv-517610` (checked 2026-12-14) | M7 | Done (M7) |
| D3 | *(Only if you want Cloud DNS)* Create a public managed zone and set the registrar's nameservers to Cloud DNS's | Console → Network services → Cloud DNS | Manage DNS next to the rest of the infra. Optional; adds propagation time | NS records | M7 | Optional |
| D4 | Create an **A record** `api.avivops.com` → static IP (C8), TTL 300. If using Cloudflare, set it to **DNS only** (grey cloud) so Google can issue the certificate | Your DNS provider | Routes the name to the load balancer | ✅ `api.avivops.com A 34.117.122.90` in Cloud DNS | M7.2 | Done (M7) |
| D5 | If the domain has **CAA** records, ensure they allow `pki.goog` (Google's CA) | DNS provider | Otherwise the managed certificate never becomes Active | ✅ no CAA records (both Google CAs allowed by default) | M7.3 | Done (M7) |

Docs: Cloud DNS zones — https://cloud.google.com/dns/docs/zones · Managed cert troubleshooting — https://cloud.google.com/load-balancing/docs/ssl-certificates/troubleshooting

---

## API keys and secrets (summary)

| Secret | Created in | Local storage | Cloud storage | CI | Rotation |
|---|---|---|---|---|---|
| `ANTHROPIC_API_KEY` | Anthropic Console → API keys. Create a **separate production key** `avivops-prod`, and set a **spend limit / usage alert** in the console (**not set yet**: skipped in M10.3; the GCP budget doesn't cover Anthropic) | `.env` (your dev key) | Secret Manager `anthropic-api-key` (done M6.7; mounted as a file, read via `ANTHROPIC_API_KEY_FILE`) | Not needed (tests are offline) | New key → new secret version → restart pod → revoke old |
| GitHub App private key | G5 | `~/.avivops/github-app.pem` | Secret Manager `github-app-private-key` (done M6.7; read via `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH`) | Not needed | Generate new key → new version → restart → delete old key in App settings |
| Webhook secret | G2 | `~/.avivops/webhook_secret` | Secret Manager `github-webhook-secret` (done M6.7; read via `AVIVOPS_WEBHOOK_SECRET_FILE`) | Not needed | Change in App settings and Secret Manager together (brief window of 401s; redeliver) |
| GitHub App ID | G4 *(not secret)* | `.env` | Deployment env var | — | — |
| `E2E_GITHUB_TOKEN` | G8 | `~/.avivops/e2e_token` (mode 600; optional, for laptop runs) | — | `production` environment secret | Before 2027-03-15: new token → `gh secret set` from the file → revoke the old one |
| `JEV_API_KEY` | TypeSafe | `.env` (optional) | **Not set** in Phase 1 (D13) | — | — |
| Langfuse keys | Local Langfuse | `.env` | **Not used** in cloud | — | — |

---

## CI/CD (GitHub repository settings)

| # | Action | Where | Why | Needed by | When |
|---|---|---|---|---|---|
| A1 | Actions **variables**: `GCP_PROJECT_ID`, `GCP_REGION`, `GKE_CLUSTER`, `AR_REPOSITORY`, `WIF_PROVIDER`, `DEPLOY_SA_EMAIL`, `AVIVOPS_URL` | Repo → Settings → Secrets and variables → Actions → Variables | Non-secret config for workflows | M8 | **Replaced (M8 decision 10)**: the same non-secret values are committed in `deploy.yml`'s `env:`, reviewed in PRs. No repository variables |
| A2 | Actions **secret** `E2E_GITHUB_TOKEN` (G8) | Repo → Settings → Environments → `production` → Secrets | E2E workflow | M9 | **Done (M9.3), as a `production` environment secret** (not a repository secret): only jobs on `main` in that environment can read it. The repository has no repository-level secrets |
| A3 | (Recommended) Environment `production` with required reviewer for deploy | Repo → Settings → Environments | Manual approval gate on deploys while learning | M8 | **Done (M8.4), without a required reviewer** (decision 9): deployment branch policy `main` only; the WIF condition requires the environment. A reviewer can be added later in one setting |

Docs: GitHub Actions variables — https://docs.github.com/en/actions/learn-github-actions/variables · secrets — https://docs.github.com/en/actions/security-for-github-actions/security-guides/using-secrets-in-github-actions

---

## Additional services

| Service | Status | Why / why not |
|---|---|---|
| **Anthropic** | **Mandatory** | The engine's LLM |
| **smee.io** | Mandatory for local dev (free) | Webhook forwarding to localhost; needs Node.js. Run the service with `uv run --env-file .env uvicorn avivops.app:app --port 8000` (without `JEV_API_KEY`, D13), then `npx smee-client --url <smee URL> --target http://127.0.0.1:8000/webhooks/github`. To test the container instead (M5.5), run `avivops:dev` on `127.0.0.1:8080` with the command in [09-m5-plan.md](09-m5-plan.md#live-container-e2e-m55--2026-12-14) (settings passed by name, key mounted read-only; never `--env-file .env`) and point smee at port 8080. Never used in production |
| **Jev (TypeSafe)** | Optional, **off** in Phase 1 | Second data processor; saves only cents (D13) |
| **Langfuse** | Optional, dev only | Holds full diffs; production use needs a data decision |
| Cloud DNS | Optional | Only if you want DNS hosted in GCP |
| Error tracking (Sentry etc.) | Future | Cloud Logging Error Reporting covers Phase 1 |
| Terraform Cloud / state bucket | Future | IaC deferred |
| Cloud SQL, Pub/Sub, Cloud Tasks, Redis | Future (Phase 2+) | See architecture D3/D4 |
| Uptime check (Cloud Monitoring) on `/healthz` | **Not used** (M10) | It would alert all the time while paused; the `avivops-left-running` and error alerts plus the E2E after each deploy cover Phase 1 |
