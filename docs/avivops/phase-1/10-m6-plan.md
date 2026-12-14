# 10 — M6 plan (Step B): GCP foundation & first GKE deploy

> Written 2026-12-14 · **Status: done 2026-12-14** (M6.0–M6.9; results and limitations under "Implementation notes"). Approved 2026-12-14, with decisions 1–10 as proposed (M6.8b included). You confirmed no other Autopilot or zonal cluster is on the billing account, so the GKE free tier covers the cluster fee.
> Branch: `avivops/m6-gke-deploy` (from `main` at `a4b5cf1`).

## Goal
The M5 image runs in a GKE Autopilot cluster in `us-central1`, with one replica. Its secrets come only from Secret Manager, mounted as files by the GKE Secret Manager add-on with Workload Identity. Nothing secret is in YAML, git or the image. It's reachable through `kubectl port-forward` (no public endpoint yet: that's M7), and its logs show up as structured JSON in Cloud Logging.

Deliverables: two small service changes (secrets read from files; Uvicorn's own logs as JSON), `deploy/k8s/` (Namespace, ServiceAccount, SecretProviderClass, Deployment, Service), an offline manifest-policy test, the documented GCP setup that you run, the recorded verification, and updated docs.

## Starting point (checked 2026-12-14)
- `main` = `origin/main` = `a4b5cf1`; 645 tests pass; `ruff check src/avivops tests/avivops` is clean.
- gcloud 595.0.0 is installed and logged in. The active project is `aviv-517610`. **No region is set**, and `gke-gcloud-auth-plugin` **isn't installed**. kubectl and Docker are installed.
- **A gap the plan has to close:** the service reads `AVIVOPS_WEBHOOK_SECRET` and `ANTHROPIC_API_KEY` from **environment variables**, but the Secret Manager add-on only **mounts files**. The add-on doesn't support syncing into Kubernetes Secrets. GKE has a separate "Secret Sync" feature for that, which Google's docs rank as less secure than the add-on. Only the App private key is already read from a file. M6.1 closes the gap (decision 1).

## Who does what
- **You** run every command that creates or changes a cloud resource (`gcloud … create/update/enable`, `kubectl apply`), in your own terminal. For each step I give you the exact commands, what each one does and what it costs. You tell me when it's done.
- **I** write the code and manifests. I also run checks that are free and change nothing: `gcloud … describe/list`, `kubectl get/describe/logs`, `kubectl apply --dry-run=server`, `kubectl port-forward`, `curl`, and a local `docker build`. I never run a billable command without your explicit OK for that command.
- No secret value is ever pasted into the chat, a command line or a file in the repository. Secrets go from the existing files (`~/.avivops/…`) or from stdin straight into Secret Manager.

## Subtasks (in order)

| # | Who | Subtask | Purpose | Files / output | Depends on |
|---|---|---|---|---|---|
| **M6.0** | me | Commit this plan. | Record the approved plan | `10-m6-plan.md` | your approval |
| **M6.1** | me | **Secrets from files.** Add the optional `AVIVOPS_WEBHOOK_SECRET_FILE` and `ANTHROPIC_API_KEY_FILE`. Exactly one of `X` and `X_FILE` may be set; setting both is an error. The file is read at startup with the same checks as the App key (must exist, size cap, readable). Leading and trailing whitespace is stripped, so a trailing newline from `--data-file` or a paste doesn't break the HMAC. The webhook secret then goes through the same validation as before (≥ 16 chars). The Anthropic key, once read, is placed in the **process's** environment (`os.environ`, in memory only) for the Anthropic SDK, so the engine stays unchanged. Errors name the variable, never the value or the file's contents. Local `.env` runs and the M5 container command are unchanged. | The add-on mounts files (D9); this keeps the key out of the pod spec, etcd and `kubectl describe` | `src/avivops/settings.py`, `src/avivops/app.py`, tests in `tests/avivops/`, `.env.example` | — |
| **M6.2** | me | **Uvicorn logs as JSON on stdout.** `python -m avivops` passes Uvicorn a `log_config` that sends `uvicorn.error` and `uvicorn.access` through the existing `JsonFormatter` to stdout, with a filter that drops access lines for `GET /healthz` (the probes would add ~25 lines a minute). | M5 limitation: Uvicorn's lines are plain text on **stderr**. GKE files unstructured stderr under severity ERROR, so "Started server process" would look like an error and break M10's log-based alerts | `src/avivops/__main__.py` (maybe `logging.py`), `tests/avivops/test_main.py` | — |
| **M6.3** | you | **GCP foundation (C1–C3).** `gcloud components install gke-gcloud-auth-plugin` (or Homebrew's equivalent, depending on how gcloud was installed), `gcloud config set compute/region us-central1`. Confirm billing is linked and create a budget with alerts at 50/90/100% (console). Enable the APIs `container`, `artifactregistry`, `secretmanager`, `compute`, `iam`, `iamcredentials`, `sts`. You tell me the **project number** (not secret; the IAM principal needs it). | Prerequisites; budget before anything billable | notes in this file | — |
| **M6.4** | me | **`deploy/k8s/` manifests** (details below), plus `tests/avivops/test_k8s_manifests.py`, an offline policy test, and `deploy/k8s/README.md` with the apply and verify commands. Checked with `kubectl apply --dry-run=client`. | The workload definition (M6.5 of the roadmap) | `deploy/k8s/*.yaml`, test, README | M6.1, M6.2, project number |
| **M6.5** | you | **Artifact Registry + first image (C4).** Create the Docker repository `avivops` in `us-central1` and run `gcloud auth configure-docker us-central1-docker.pkg.dev`. I build `--platform linux/amd64` locally (free); you push `us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:<git-sha>`. I then check the pushed digest and architecture with `gcloud artifacts docker images describe`. | Autopilot pulls amd64 images from the registry (M5 limitation) | notes | M6.3, M6.4 (the tag is the M6.4 commit) |
| **M6.6** | you | **Autopilot cluster (C5)** `avivops`, regional `us-central1`, created with `--enable-secret-manager` (Workload Identity is on by default in Autopilot); then `gcloud container clusters get-credentials`. I verify `secretManagerConfig` and the cluster version. Creation takes about 10 minutes. | Runtime (D7) | notes | M6.3 |
| **M6.7** | you | **Secrets + IAM (C6, C7).** Create `github-webhook-secret` (from `~/.avivops/webhook_secret`), `github-app-private-key` (from `~/.avivops/github-app.pem`) and `anthropic-api-key`: a **new production key** `avivops-prod` with a spend limit in the Anthropic console, entered through stdin (`--data-file=-`), never on the command line. Then grant `roles/secretmanager.secretAccessor` **on each of the 3 secrets** (not project-wide) to `principal://iam.googleapis.com/projects/<PROJECT_NUMBER>/locations/global/workloadIdentityPools/aviv-517610.svc.id.goog/subject/ns/avivops/sa/avivops`. I check the bindings with `get-iam-policy` (no values are read). | D9: secrets only in Secret Manager; least privilege | notes | M6.3 |
| **M6.8** | you apply, I verify | **Deploy and verify.** You run `kubectl apply -f deploy/k8s/`. I run the checks under "How we'll verify" and record the results here. | Roadmap M6 acceptance | results in this file | M6.4–M6.7 |
| **M6.9** | me | **Docs + PR.** README status, roadmap M6 ✅ with as-built notes, checklist C1–C7 marked done, architecture §5 (`deploy/k8s/` as built) and D9 (the `_FILE` variables), limitations carried into M7. Check PR-readiness, push, open one PR. | Docs match the build | docs | M6.8 |

M6.3 doesn't depend on M6.1, M6.2 or M6.4, and you can run it whenever you like. M6.5–M6.7 only need M6.3 (and the M6.4 commit for the image tag). After each **code** subtask: `uv run pytest`, `uv run ruff check src/avivops tests/avivops`, one commit, a short report, then I wait for your "continue". **External** subtasks get one commit each that records their (non-secret) results in this file.

## The manifests (M6.4)

| File | Content |
|---|---|
| `namespace.yaml` | `avivops` |
| `serviceaccount.yaml` | KSA `avivops/avivops`, `automountServiceAccountToken: false` (decision 8). No GCP service-account annotation: IAM goes straight to the KSA principal |
| `secretproviderclass.yaml` | `provider: gke`, three entries `projects/aviv-517610/secrets/<name>/versions/latest` → files `webhook-secret`, `github-app.pem`, `anthropic-api-key` |
| `deployment.yaml` | `replicas: 1`; `strategy: Recreate` (never two pods at once: dedupe and coalescing live in memory, D3); `terminationGracePeriodSeconds: 120` (> 90 s drain); `enableServiceLinks: false`; pod `securityContext`: `runAsNonRoot`, `runAsUser/runAsGroup/fsGroup: 10001`, `seccompProfile: RuntimeDefault`; container `securityContext`: `readOnlyRootFilesystem`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`; `containerPort: 8080`; probes on `/healthz` (startup: up to ~2 min while the graph builds; readiness every 10 s; liveness every 20 s, 3 failures); resources (decision 3); CSI volume `secrets-store-gke.csi.k8s.io` mounted **read-only** at `/run/secrets/avivops`; env: `AVIVOPS_WEBHOOK_SECRET_FILE`, `ANTHROPIC_API_KEY_FILE`, `AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH` (files under the mount), `AVIVOPS_GITHUB_APP_CLIENT_ID`, `AVIVOPS_ALLOWED_ACCOUNT_IDS`, `AVIVOPS_LOG_LEVEL=INFO`. **No** `JEV_API_KEY`, `LANGFUSE_*`, `ANTHROPIC_API_KEY` or `AVIVOPS_WEBHOOK_SECRET` |
| `service.yaml` | `ClusterIP`, port 80 → 8080 (M7 adds the Ingress in front of it) |

**`test_k8s_manifests.py`** (offline, PyYAML) asserts that: every object is in `avivops`; there's 1 replica and `Recreate`; the grace period is greater than `DEFAULT_DRAIN_TIMEOUT_S`; the security-context fields above are set; the probes use `/healthz` on 8080; the secret volume is read-only and the `*_FILE`/`_PATH` variables point inside it; the env contains no `JEV_*`, `LANGFUSE_*`, `ANTHROPIC_API_KEY` or `AVIVOPS_WEBHOOK_SECRET`, and no `secretKeyRef`; there is no `kind: Secret`; the image is from `us-central1-docker.pkg.dev/…` with a non-`latest` tag; the SecretProviderClass names exactly the three secrets.

## Decisions to approve

1. **Secrets reach the app as files, through `*_FILE` variables (M6.1).** *Alternative:* GKE Secret Sync → Kubernetes Secret → `env.valueFrom.secretKeyRef`. That needs no code change, but the values would live in etcd and in the pod's environment, and Google's docs recommend the add-on over it. *Rejected:* a shell wrapper that exports the files as variables (it puts a shell in the start path, against M5 decision 1). Putting the Anthropic key into `os.environ` in the service process is the smallest change that leaves the engine untouched. The key never appears in the pod spec. Rotation stays "new version + restart" (D9), so the add-on's auto-rotation stays **off**.
2. **Uvicorn JSON logging and the `/healthz` access-line filter go in now (M6.2)**, not in M10. Otherwise the M6 acceptance criterion "logs are JSON and parsed in Cloud Logging" holds only for our own lines.
3. **Resources: requests `cpu: 250m`, `memory: 1Gi`; memory limit = request; no CPU limit** (Autopilot lets the pod burst during startup). Reviews are I/O-bound. About $11.7/month against about $19.8 for D7's suggested 500m. If startup or memory looks tight, I'll measure with `kubectl top` in M6.8 and adjust in M10.
4. **Cluster:** Autopilot, **regional** `us-central1` (Autopilot clusters are always regional), default release channel, Secret Manager add-on enabled at creation. No other options.
5. **Secrets:** global secrets with automatic replication. The manifests use `versions/latest`, so a pod restart picks up a rotated version without a manifest change.
6. **Non-secret identifiers are committed** in the manifests: project ID, image path, App client ID and the allowlisted GitHub account IDs. None of them are secret (checklist), and plain manifests (D10) can't template them. The image is referenced by `:<git-sha>`. M8 will replace it with `kubectl set image`.
7. **PyYAML moves into the `dev` group explicitly** for the manifest test. It's already in `uv.lock` (it comes in through LangChain), so nothing new is downloaded.
8. **`automountServiceAccountToken: false`**: the app never calls the Kubernetes API, and the add-on gets its own token for Workload Identity. If the mount fails because of this, I'll switch it to `true`, record why, and change nothing else.
9. **Who runs what**, as above: all billable or state-changing cloud commands are yours.
10. **Optional (recommended), M6.8b: one live review through the cluster** (a few cents). Startup proves the App key parses and that an Anthropic key *exists*, but not that the production Anthropic key *works*. You'd run `kubectl port-forward` plus `npx smee-client --target http://127.0.0.1:8080/webhooks/github` (the App still points at smee) and open a tiny PR in `avivops-sandbox`. The pod in GKE then posts the review. Otherwise this is first proven in M7.

## Acceptance criteria
- The pod is `Running` and `1/1 Ready`, as UID 10001 with a read-only root filesystem. No restarts once stable.
- `kubectl port-forward` → `GET /healthz` 200; an unsigned `POST /webhooks/github` → 401.
- Secrets come only from Secret Manager: no `kind: Secret` in the namespace, no secret value in any YAML, in git, in `kubectl describe` or in the container's environment. A **names-only** listing of the environment shows no `JEV_API_KEY`, `LANGFUSE_*`, `ANTHROPIC_API_KEY` or `AVIVOPS_WEBHOOK_SECRET` in the pod spec. The mounted files are readable by UID 10001, checked with `ls -ln` (contents never printed).
- IAM: `secretAccessor` granted only on the three secrets, only to the `avivops/avivops` KSA principal.
- Restart works: `kubectl rollout restart` → new pod Ready; the old pod's logs show the drain (`service stopping`, `dropped: 0`) within the grace period.
- Cloud Logging: the pod's entries are `jsonPayload` with the correct `severity` (INFO, not ERROR), Uvicorn's lines included; no `/healthz` access lines.
- The image in Artifact Registry is `linux/amd64`, tagged with the commit SHA.
- `uv run pytest` passes (645 + new tests) offline; `ruff check src/avivops tests/avivops` is clean.

## How we'll verify
- **Offline (free):** pytest (the `_FILE` loading and its errors, Uvicorn log config and the healthz filter, manifest policy), ruff, `kubectl apply --dry-run=client`, a local amd64 build.
- **Cluster (free, read-only), M6.8:** `kubectl get/describe pod`; `kubectl exec … -- id`; `ls -ln /run/secrets/avivops`; a Python one-liner printing **sorted environment variable names only**; `kubectl port-forward svc/avivops 8080:80` + `curl`; `kubectl rollout restart` + `kubectl logs --previous`; `gcloud logging read 'resource.type="k8s_container" AND resource.labels.namespace_name="avivops"' --limit 20 --format=json` (checking `jsonPayload.severity`, no `textPayload`); `gcloud secrets get-iam-policy` for each secret; `kubectl top pod`.
- **Paid, optional (M6.8b):** one simple-path review through smee → port-forward (~$0.01).

## Cost notes
| Item | Estimate | Source |
|---|---|---|
| GKE cluster management fee | $0.10/h ≈ $73/month, **offset by the GKE free tier** ($74.40/month credit per billing account, enough for one Autopilot cluster). Only if this is the billing account's only Autopilot/zonal cluster | GKE pricing page (fetched today) |
| Autopilot pod (us-central1, general-purpose) | $0.0445 per vCPU-h + $0.0049225 per GiB-h → 250m/1Gi ≈ **$0.016/h ≈ $11.7/month**; 500m/1Gi ≈ $19.8/month; ephemeral storage (1 GiB default) ≈ $0.10/month | GKE pricing page (fetched today) |
| Artifact Registry | ~0.15 GB compressed image; roughly free (0.5 GB free tier) to a few cents/month as images pile up | **from memory, not verified** (the pricing page didn't load); check before M6.5 |
| Secret Manager | 3 active versions, a few accesses per pod start: probably within the free tier | **from memory, not verified**; check before M6.7 |
| Cloud Logging | JSON lines without healthz noise: well within the free ingestion allowance | **from memory, not verified** |
| Anthropic | $0 in M6; ~$0.01 if you choose M6.8b | M4/M5 measurements |

**M6 total: about $12/month while the pod runs**, plus cents. **To stop paying:** `kubectl delete -f deploy/k8s/` stops pod billing; `gcloud container clusters delete avivops --region us-central1` also stops the cluster fee (if the free tier doesn't cover it). M7 then adds a load balancer forwarding rule and a static IP; their costs are covered in the M7 plan.

## Out of scope (later milestones)
Static IP, Ingress, managed certificate, DNS, and moving the GitHub webhook to the cloud (M7). CI build/deploy, Workload Identity Federation for Actions, digest pinning (M8). Log-based alerts, uptime check, resource tuning (M10). Readiness failing during the shutdown drain (§8): it doesn't matter with port-forward and is reviewed in M7, when a load balancer sits in front.

## Risks
- **Mounted-file ownership:** Google's docs don't say whether the add-on honours `fsGroup` or which file mode it uses. If UID 10001 can't read the files, I'll stop and propose a fix (e.g. the add-on's file-permission options, if any) rather than run as root.
- **Autopilot admission:** Autopilot may reject or change parts of the spec (e.g. grace period limits, resource rounding, the CPU:memory ratio of 1:1–1:6.5). `kubectl apply --dry-run=server` and the actual applied spec will show it, and I'll record any change.
- **Startup time at 250m CPU:** importing LangChain/LangGraph and building the graph may take tens of seconds. The startup probe allows ~2 minutes.
- **Trailing newlines in secrets:** handled by stripping in M6.1. Even so, M6.7 creates secrets from files without adding newlines.
- **Free-tier assumption:** if the billing account already has an Autopilot or zonal cluster, the ~$73/month fee is real. Please confirm before M6.6.
- **The add-on's GA status** isn't stated in the docs. If `--enable-secret-manager` is refused on the cluster version, the fallback is D9's documented simplification (a Kubernetes Secret from local files, marked temporary), and only with your approval.

---

## Implementation notes

### M6.1 and M6.2 (2026-12-14)
- **M6.1** (`157283e`): `AVIVOPS_WEBHOOK_SECRET_FILE` and `ANTHROPIC_API_KEY_FILE` (`settings.secret_from_env`), as planned. A blank `X=` doesn't conflict with `X_FILE`.
- **M6.2** (`8adeb2d`): `avivops.logging.uvicorn_log_config()`, handed to Uvicorn by `python -m avivops`. A local run with both secrets as files showed every line as JSON on stdout, stderr empty, `/healthz` lines dropped. After SIGTERM and a clean drain, the process ends with signal code `-15`: Uvicorn re-raises the signal it handled. To be confirmed as a normal stop in GKE (M6.8).

### M6.3: GCP foundation (2026-12-14, you)
- gcloud 595.0.0 (Homebrew cask `gcloud-cli`); account and project `aviv-517610` were already set. **Project number `936912439652`** (for the IAM principal, M6.7).
- `gke-gcloud-auth-plugin` was installed but not on `PATH`. Fixed by sourcing the cask's `path.zsh.inc` in `~/.zshrc`. `gke-gcloud-auth-plugin --version` → `Kubernetes v37.0.0-44-gb712ef473`.
- `compute/region` = `us-central1`.
- APIs enabled: `container`, `artifactregistry`, `secretmanager`, `compute`, `iam`, `iamcredentials` (already), `sts` (enabled now).
- Billing linked. An existing budget alert was updated to **₪70/month**. ₪39 of it was already spent this month on the `avivops.com` domain registration (a one-time cost).

### M6.4: manifests (2026-12-14)
- `deploy/k8s/00-namespace.yaml`, `10-serviceaccount.yaml`, `20-secretproviderclass.yaml`, `30-deployment.yaml`, `40-service.yaml`, plus `deploy/k8s/README.md` (build, deploy, check, restart, stop). The **numeric prefixes** are new compared with the plan: `kubectl apply -f <dir>` reads files alphabetically, and the Namespace must come first.
- **Image tag = the commit whose source is in the image.** The manifest can't carry the SHA of its own commit. First set to `8adeb2d0e1c9` (M6.2); changed in M6.5 to `ef5a8ee13eb3` (the M6.4 commit), because M6.4's PyYAML dev-group entry changed `pyproject.toml`/`uv.lock`, which are copied into the build (the installed packages are the same: `--no-dev`).
- Allowlist: one account ID (yours). Add your partner's ID here when they install the App.
- `tests/avivops/test_k8s_manifests.py`: 16 policy tests. Secret references are checked on the parsed YAML; secret-looking values on the raw text. PyYAML is in the `dev` group (already locked through LangChain).
- **Not done yet:** `kubectl apply --dry-run`. Even client mode needs an API server, and the SecretProviderClass kind exists only once the cluster's add-on is on. It runs as `--dry-run=server` in M6.8 before the real apply.

### M6.5: Artifact Registry and the first image (2026-12-14)
- **Repository** `projects/aviv-517610/locations/us-central1/repositories/avivops` (Docker, Google-managed encryption), created by you; `gcloud auth configure-docker us-central1-docker.pkg.dev`.
- **Image** `us-central1-docker.pkg.dev/aviv-517610/avivops/avivops:ef5a8ee13eb3`. Built by me with `docker build --platform linux/amd64` after checking that the image inputs (`src/`, `pyproject.toml`, `uv.lock`, `README.md`, `.dockerignore`, `Dockerfile`) match commit `ef5a8ee13eb3`. Pushed by you.
  - Tag → OCI image index `sha256:c30d37b9…2bbfe`: one `linux/amd64` manifest (`sha256:b31b8523…33435`) and a BuildKit provenance attestation (`unknown/unknown`, BuildKit's default; ignored by Kubernetes).
  - **75.5 MB** in the registry (compressed layers; M5's 353 MB was the uncompressed size). 7 layers.
  - Config as pushed: user `10001:10001`, `CMD ["python", "-m", "avivops"]`, port 8080. Environment variable names: `GPG_KEY`, `LANG`, `PATH`, `PORT`, `PYTHONDONTWRITEBYTECODE`, `PYTHONUNBUFFERED`, `PYTHON_SHA256`, `PYTHON_VERSION`. All come from the base image or our Dockerfile; `GPG_KEY` is the public key ID the base image uses to verify Python's source, not a secret.
- **Local start under amd64 emulation** (throwaway secrets as files at `/run/secrets/avivops/`, `--read-only`, `--cap-drop ALL`, `no-new-privileges`): ready in ~4 s, `/healthz` 200, unsigned webhook 401.
- `deploy/k8s/30-deployment.yaml` now references `:ef5a8ee13eb3`. `deploy/k8s/README.md` gained "Pause and resume" (scale to 0/1) and "Full teardown and rebuild", at your request: the workload is paused when you're not testing or demoing.

### M6.6: Autopilot cluster (2026-12-14, you)
- `gcloud container clusters create-auto avivops --location us-central1 --release-channel regular --enable-secret-manager`, then `get-credentials` (context `gke_aviv-517610_us-central1_avivops`).
- Checked (read-only): `RUNNING`, Autopilot, Regular channel, control plane **1.36.6-gke.1146000**; `secretManagerConfig.enabled: true`; Workload Identity pool `aviv-517610.svc.id.goog`. CSI driver `secrets-store-gke.csi.k8s.io` installed with `tokenRequests` for that pool (the driver gets its own token, so `automountServiceAccountToken: false` should hold). `SecretProviderClass` CRD present.
- **Server-side dry run** of `deploy/k8s/`. As expected, the Namespace is accepted and the namespaced objects fail only because the namespace isn't persisted in a dry run. The same objects dry-run in `default` were **all accepted**. Autopilot's changes: it added `ephemeral-storage: 1Gi` (request = limit, its default) and nothing else. No CPU limit was added (the cluster supports bursting); grace period 120 s and both security contexts unchanged.
- Local kubectl is **1.34** (Docker Desktop's, `/usr/local/bin`) against a 1.36 server, outside the ±1 supported skew. It works so far; installing a current kubectl is recommended.

### M6.7: secrets and IAM (2026-12-14, you)
- Secrets `github-webhook-secret` (from `~/.avivops/webhook_secret`, trailing newline removed with `tr -d '\n'`), `github-app-private-key` (from `~/.avivops/github-app.pem`) and `anthropic-api-key`. The last one holds a **new production key `avivops-prod`**, entered through hidden `read -rs` and piped with the `printf` builtin. All three are labelled `app=avivops` and use automatic replication.
- Before creation, a hash-only comparison showed the webhook-secret file matches the local `.env` value, i.e. the secret configured in the GitHub App. No value was printed.
- Checked (read-only, no values): exactly 3 secrets in the project, each with **one enabled version**. Each secret's IAM policy has exactly **one** binding, `roles/secretmanager.secretAccessor` for `principal://iam.googleapis.com/projects/936912439652/locations/global/workloadIdentityPools/aviv-517610.svc.id.goog/subject/ns/avivops/sa/avivops`, with no condition. The grant is per secret, not project-wide.

### M6.8: deploy and verification (2026-12-14)
You applied `kubectl apply -f deploy/k8s/`; the rollout completed. My checks were read-only; no secret value was printed.

| Check | Result |
|---|---|
| Rollout | Deployment `1/1`, pod `Running`, **0 restarts**, QoS Burstable. Node `ek-standard-8`, `amd64` (Autopilot added it on demand) |
| Startup events | Expected and harmless: `FailedScheduling` (no node yet) → scale-up; one `FailedMount` (the Secret Manager CSI driver was still registering on the new node) → retried and mounted; image pulled in 15 s; one startup-probe failure before the port was bound. Process start to "Application startup complete": 0.16 s |
| User | `uid=10001 gid=10001` |
| Filesystem | `/`, `/tmp` and the secret mount are read-only (writes fail with "Read-only file system") |
| Service-account token | Not mounted (`automountServiceAccountToken: false`), and the Secret Manager mount works without it: **decision 8 holds** |
| Secret files | `/run/secrets/avivops/{webhook-secret, github-app.pem, anthropic-api-key}`, readable by UID 10001; 64, 1679 and 106 bytes (the webhook secret's newline was stripped; the key matches the local file's size). **Finding:** the add-on writes them `0644 root:root` and ignores `fsGroup`. That's acceptable with a single non-root process per container; recorded as a limitation |
| Environment (names only) | The six `AVIVOPS_*`/`ANTHROPIC_API_KEY_FILE` settings, base-image variables and Kubernetes' standard `KUBERNETES_*` API address (`enableServiceLinks: false` doesn't remove those). **No** `ANTHROPIC_API_KEY`, `AVIVOPS_WEBHOOK_SECRET`, `JEV_*` or `LANGFUSE_*`; `ANTHROPIC_API_KEY` is absent from PID 1's initial environment too |
| Kubernetes Secrets | None in the namespace |
| `port-forward svc/avivops` | `GET /healthz` → 200 `{"status":"ok"}`; unsigned `POST /webhooks/github` → 401 `missing_signature`; `GET /docs` → 404 |
| Logs (`kubectl logs`) | JSON lines only: Uvicorn startup, `worker queue started` (2 workers), `service starting` (1 allowed account), the 401 and its access line |
| Cloud Logging | All 9 entries are `jsonPayload` on `stdout` with the right `severity` (INFO; WARNING for the rejected webhook). No `textPayload`, no stderr, **no `/healthz` probe lines** |
| Resources (idle) | `kubectl top`: 3m CPU, 127 MiB of the 1 GiB request. Review-time usage is measured in M6.8b; tuning in M10 |
| Local kubectl | Still 1.34 (`/usr/local/bin`) against a 1.36 server; everything above worked, with only the skew warning |

**Restart test** (`kubectl -n avivops rollout restart deploy/avivops`, run by me with your OK, 14:09:13 UTC):
- `Recreate` worked as intended: the old pod `…-26k6d` was stopped before the new pod `…-6b9b8f9d58-n6ld2` was created (same node; image already present, no pull). `rollout status` reported success after **~14 s**.
- Old pod, from Cloud Logging, all JSON: `Shutting down` (14:09:15.900) → `service stopping` → `worker queue stopped` **`dropped: 0`** → `Application shutdown complete` → `Finished server process` (14:09:16.003). The drain took ~0.1 s (idle), far inside the 120 s grace period, so no SIGKILL was needed. The container's exit code isn't visible once the pod is deleted; the M6.2 note about Uvicorn re-raising SIGTERM (`-15`) remains unobserved in GKE and is harmless either way.
- New pod: container started 14:09:21, Uvicorn's first line 14:09:26.7 (~5 s of imports), startup complete 0.14 s later. One startup probe was refused inside that window, as expected. `1/1 Ready`, 0 restarts, `/healthz` 200 through `port-forward`.

**M6.8b live review** (approved; run 15:12 UTC through `kubectl port-forward` + `smee-client`, no local AvivOps running):
- Test PR [avivamidor1/avivops-sandbox#4](https://github.com/avivamidor1/avivops-sandbox/pull/4) (one 4-line docs file, branch `m6-gke-e2e`) was opened at 15:12:11. The pod logged `webhook queued` (`202`) at 15:12:15 and `installation token created` 0.4 s later. That proves the GitHub App key from Secret Manager works. It then logged `review job finished` with outcome **`full`**, `risk_level: low` and `duration_ms: 7218`, which proves the production Anthropic key works.
- The comment was posted by `avivops-review-bot` at 15:12:22: Risk 🟢 Low, complexity 1/10, confidence 0.95, 1,960 characters, with the `avivops:review v1 sha=…` marker.
- Logs: the same 4 lines appear in Cloud Logging as JSON with severity INFO. A scan of the pod's last 10 min of logs for token prefixes (`ghs_`, `sk-ant`), private-key headers and the PR's file name or text found **0** matches.
- Resources: right after the review, `kubectl top` showed 3m CPU and 116Mi, far below the 1Gi request. 0 restarts.
- Small finding: the access line shows GitHub's IP (`140.82.115.80`) rather than `127.0.0.1`. smee-client forwards `X-Forwarded-For`, and Uvicorn trusts proxy headers from localhost (the port-forward source). This is harmless here. Revisit with M7's load balancer.
- The PR was closed unmerged and its branch deleted. Estimated cost of the review: about $0.01.

### M6.9: docs and limitations carried forward (2026-12-14)
Docs updated: phase README status, roadmap M6 (✅, as built), checklist C1–C7 (done) and the secrets summary, architecture D7, D9 and §5. All acceptance criteria above are met. The deviations from the plan text are recorded above: numeric file prefixes, image tag = the M6.4 commit, and the `--dry-run=server` check moved to M6.6. 690 offline tests pass; `ruff check src/avivops tests/avivops` is clean.

Carried into M7 and later:
- **Webhook URL:** the GitHub App still points at smee. M7 moves it to `https://api.avivops.com/webhooks/github`; until then, a live review needs `port-forward` + `smee-client` (M6.8b).
- **Readiness during the drain:** `/healthz` keeps returning 200 while the service drains after SIGTERM (§8). That's harmless with port-forward. Review it in M7, when a load balancer sends traffic by readiness. *Corrected in M7.3:* this was wrong. Uvicorn closes its socket before the drain, so `/healthz` is refused during it ([11-m7-plan.md](11-m7-plan.md)).
- **Forwarded client IP:** Uvicorn trusts `X-Forwarded-For` from `127.0.0.1` (its default), which is why the M6.8b access line showed GitHub's IP. Behind the M7 load balancer, decide which proxy headers to trust (`--forwarded-allow-ips`) so the logged client IP is the real one.
- **Secret files are `0644 root:root`** (the add-on ignores `fsGroup`). Acceptable with one non-root process per container; revisit if a sidecar is ever added.
- **Exit code after SIGTERM** (`-15`, M6.2) isn't visible in GKE once the pod is deleted; the drain itself is verified (`dropped: 0`).
- **Library warnings** written straight to stderr (not through `logging`) would still arrive as plain-text ERROR entries. None were seen in M6; M10's log-based alerts should filter on `jsonPayload`.
- **Image tag** is set by hand in `30-deployment.yaml`; M8 builds, pushes and runs `kubectl set image` (and pins base images by digest).
- **Allowlist** holds one account ID; add your partner's when they install the App (`AVIVOPS_ALLOWED_ACCOUNT_IDS` in `30-deployment.yaml`).
- **Resources:** 250m/1Gi; measured 3m CPU / 116–127 MiB idle and right after a review. Tuning (likely a lower memory request) belongs to M10.
- **Local kubectl 1.34** against a 1.36 server is outside the supported skew; install a current kubectl (`gcloud components install kubectl` or Homebrew) before M7.
- **Cost:** about $0.016/h while the pod runs (≈ $11.7/month); the cluster fee is covered by the free tier. M7 adds a load-balancer forwarding rule and a static IP that bill even when the pod is scaled to 0. The ₪70/month budget will likely be too tight then, so consider raising it to about ₪150 before M7.
- **Pausing:** the workload may be scaled to 0 when not in use (`deploy/k8s/README.md`, "Pause and resume"); scale it back to 1 before any test.
