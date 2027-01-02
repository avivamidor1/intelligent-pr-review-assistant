# AvivOps runbook

> What to do when something is wrong, or due. Commands run from the repository root with your own `gcloud` login (project `aviv-517610`, region `us-central1`) and `gcloud container clusters get-credentials avivops --location us-central1`.
> Written in M10.5 (2026-12-15), updated for Terraform and Helm (Phase 2, M17). It stays in `phase-1/` because the alert emails point here. How deploys, costs and the release work: [chart README](../../../deploy/helm/avivops/README.md). Terraform: [infra/README.md](../../../infra/README.md). Design: [phase 1](02-architecture.md) (§7 security, §8 failure handling) and [phase 2](../phase-2/02-architecture.md).

## Quick facts

| | |
|---|---|
| Normal state | **Paused**: no Ingress, 0 pods; only the static IP bills (≈ $0.24/day) |
| Live | `https://api.avivops.com` (Ingress + 1 pod, ≈ $0.04/h) |
| Deployed image | `kubectl -n avivops get deploy avivops -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'` |
| Paused or live | Declared in Git: `live` in [`values-production.yaml`](../../../deploy/helm/values-production.yaml) |
| Deploys | merge to `main` → `deploy.yml`: Terraform if the infrastructure changed, then Helm if the app or the chart did → `e2e.yml` (resumes for the test if paused, then pauses again) |
| Infrastructure | Terraform in [`infra/production`](../../../infra/production/), changed [by PR](#infrastructure-terraform); drift is checked every Monday |
| Alerts | email channel `AvivOps email`; three policies from [`deploy/monitoring/`](../../../deploy/monitoring/) |
| Budget | ₪70/month GCP budget with email alerts. **Anthropic has no spend limit yet** (M10.3, skipped): only Anthropic's own billing emails would show a runaway bill |

## Dates

| When | What | How |
|---|---|---|
| **Open task: from 2027-01-14, before 2027-01-28**, then again about every 45 days | Certificate renewal (it renews only while the LB is up): one PR to go live, one to pause | [Certificate renewal](#certificate-renewal) |
| **Before 2027-03-15** | The E2E token `avivops-e2e` expires | [E2E token renewal](#e2e-token-renewal) |
| From 2027-09-01 at the earliest | Google may start charging for alerting (≈ $0.35 per metric reference a month) | Re-check the Cloud Monitoring pricing page; the two metric policies would be affected |

## Alerts

A new or edited **log-based** policy (`avivops-error-logged`) took more than 3 minutes before it evaluated entries (M10.4). Wait ~15 minutes after changing it before relying on it.

| Alert | Means | Do |
|---|---|---|
| **`avivops-error-logged`** (ERROR) | The service logged ERROR or above. At most one email per 30 min; the alert closes after 1 day | 1. [Logs: errors](#reading-logs) around the alert time. 2. Find the `review job finished` line with `outcome` = `fatal`, `github_error` or `timeout`, and its `repo`, `pr`, `job_id`. 3. Match it in [Common failures](#common-failures). The PR shows the failure notice; a new push or a redelivery retries the commit. An entry with `"drill": true` is a fire drill, not a failure |
| **`avivops-container-restarts`** (ERROR) | The container restarted within 15 min. A deploy replaces the pod and doesn't count | `kubectl -n avivops get pods` and `kubectl -n avivops describe pod <pod>` (`Last State`, `Reason`); `kubectl -n avivops logs <pod> --previous`. Exit code 3 at start = missing or invalid configuration (fail fast); `OOMKilled` = memory. If a deploy caused it, [roll back](#rollback) |
| **`avivops-left-running`** (WARNING) | The pod has been up for more than 4 h, so the LB is up too (≈ $0.6/day) | `deploy/workload.sh status`. If live isn't intended (a forgotten pause, or a red `restore` job in `e2e`): `deploy/workload.sh pause`. During an intended live window (certificate renewal, a demo), ignore it; it closes once paused |

The alert definitions are files: change the file, run `uv run pytest tests/avivops/test_monitoring_policies.py`, open a PR. Terraform shows the plan there and applies it on the merge; the policy keeps its ID. IDs are in [14-m10-plan.md](14-m10-plan.md) (M10.3).

## Status, resume, pause

**Normally a PR** that changes `live` in [`values-production.yaml`](../../../deploy/helm/values-production.yaml):

| | `live: true` | `live: false` |
|---|---|---|
| The merge | creates the Ingress and 1 pod, waits for stable HTTPS, then runs the E2E | removes the Ingress and the pod; the certificate, IP and DNS record stay |
| Then | ≈ $0.04/h until you pause; `avivops-left-running` emails after 4 h | the E2E resumes for its test and pauses again (≈ $0.03) |

While live, every merge that deploys restarts the pod: webhooks in that window get a 502 (35 s, measured on 2027-01-01).

The script is for emergencies, from an up-to-date `main`; what it changes lasts until the next deploy.

```bash
deploy/workload.sh status    # paused | live | break | absent
deploy/workload.sh declared  # what Git says: paused | live
deploy/workload.sh resume    # Ingress + 1 pod; waits up to 15 min for 3 stable rounds of /healthz 200 + unsigned webhook 401
deploy/workload.sh pause     # 0 pods, no Ingress; waits for the LB to go. With kubectl if Helm fails (then exits 1)
gcloud compute forwarding-rules list   # empty while paused
```

Don't pause or resume while a `deploy` or `e2e` run is in progress. Webhooks sent while paused are lost: [redeliver them](#redelivering-webhooks) or push again.

## Deploy and rollback

**Deploy** = merge to `main` a change to the code, the image files, the chart or its values, the deploy scripts or `deploy.yml`; or *Actions → deploy → Run workflow*, which always applies and deploys `main`. Every deploy starts `e2e` (≈ $0.03 paused, ≈ $0.02 live). Changes under `infra/` or `deploy/monitoring/` go through [Terraform](#infrastructure-terraform) first; if nothing else changed, neither the deploy nor the E2E runs.

<a id="rollback"></a>**Rollback** = a revert PR (GitHub's *Revert* button). After a failed run, the next merge that starts `deploy.yml` applies and deploys everything, so the revert is always a real deploy. In an emergency, [put back an earlier image](../../../deploy/helm/avivops/README.md#roll-back) with one Helm command; it lasts until the next deploy. Don't use `helm rollback` for that (some revisions are live ones, from the E2E).

<a id="failed-deploy"></a>**A deploy that fails while live.** `Recreate` stops the good pod first, so the service is down from the start of the rollout. If the new pod isn't Ready within 5 minutes, Helm puts the previous revision back by itself and the run is red.
1. Don't run *deploy* by hand: `main` still declares the broken version, and the outage would start again.
2. `curl -i https://api.avivops.com/healthz` → 200, and `helm history avivops -n avivops`: the last revision is `deployed`.
3. Merge the revert, or a fix.
4. [Redeliver](#redelivering-webhooks) the webhooks that got a 502.

**Measured on 2027-01-01** (a bad setting, merged on purpose): down for 5 min 20 s, with 502 on every request: Helm's 5 minutes, then the good pod was back in under half a minute. `helm history` showed the bad revision as `failed`, then *Rollback to 20* as `deployed`. `avivops-error-logged` opened after 50 s; `avivops-container-restarts` only after 5 minutes, when the service was coming back. So the first email means it is probably still down. The cause is in the [error logs](#reading-logs) (*Application startup failed*, and the line above it).

## Infrastructure (Terraform)

Everything in GCP that Terraform manages is listed in [infra/README.md](../../../infra/README.md#production-whats-in-it-07-m13-planmd). Change it in Git, not in the console: the next apply undoes a manual change to anything the code declares.

**Change it by PR.** The check `infra / plan` shows what would change; read it in the check's log. The merge runs `infra-apply`, then the app deploy if the app changed too. A failed apply stops the deploy. PR logs are public: never put a secret value or an email address in `infra/`.

| Symptom | Means | Do |
|---|---|---|
| `infra / plan` red: *Instance cannot be destroyed*, or *refused: … replace* / *delete* / *forget* | The change would delete or recreate something. It can look harmless: a `description` on the static IP does it | Don't merge (GitHub blocks it). Find another way, or, if it's really intended, follow [the guard](../../../infra/README.md#changing-production-through-a-pr-since-m14) |
| `infra / plan` or `infra-apply` red: *403*, *Required '…' permission* | A CI account lacks a role | Add the role in `infra/bootstrap` by PR, and [apply it yourself **before** merging](../../../infra/README.md#changing-bootstrap-you). Then *Re-run failed jobs* on the red run |
| `infra-apply` red during the apply | Some changes may already be applied; Terraform recorded those. The app wasn't deployed | Read the error. Temporary (a timeout, a 5xx): *Re-run failed jobs*, which plans again and applies the rest. A wrong value: fix or revert it by PR |
| *Error acquiring the state lock* | Another apply is running, or a killed one left its lock | Check that no `deploy` run and no local apply is in progress. Then, in `infra/production`: `terraform init` and `terraform force-unlock <ID from the error>`, and re-run |
| `drift` red | Production differs from `main`; the run's summary names the resource. Nothing was changed | Keep the change: put it in the code by PR. Undo it: *Actions → deploy → Run workflow* (≈ $0.03 for the E2E). Then *Actions → drift → Run workflow* must be green |

- **Drift only covers what the code declares.** A label or setting that isn't in `infra/` is not reported.
- **The weekly check stops by itself** after 60 days without repository activity: re-enable it in the Actions tab.
- **Rebuilding from nothing:** one list, [04 §6](../phase-2/04-manual-prerequisites.md#6-rebuild-from-nothing-for-reference).

## Reading logs

Cloud Logging → Logs Explorer. Base query for the service:

```
resource.type="k8s_container"
resource.labels.namespace_name="avivops"
resource.labels.container_name="avivops"
```

Add one line:

| To find | Add |
|---|---|
| Errors | `severity>=ERROR` |
| Every finished review | `jsonPayload.msg="review job finished"` (fields `outcome`, `reason`, `duration_ms`, `risk_level`, `degraded`) |
| One PR | `jsonPayload.repo="<owner>/<repo>"` and `jsonPayload.pr=<number>` |
| One GitHub delivery | `jsonPayload.delivery_id="<X-GitHub-Delivery>"` |
| One job | `jsonPayload.job_id="<id from the failure notice>"` |
| Rejected webhooks | `jsonPayload.msg="webhook rejected"` (`reason`, e.g. `missing_signature`, `bad_signature`) |

Logs never contain diffs, PR text, tokens or keys (D11): don't add them while debugging. For one more line per GitHub call (method, path, status, duration), set `logLevel: DEBUG` in `values-production.yaml` by PR, and set it back afterwards.

## Common failures

| Symptom | Likely cause | Fix |
|---|---|---|
| PR has no AvivOps comment | Workload paused when the webhook came; draft PR; account not in the allowlist; or the delivery failed | `workload.sh status`; GitHub App → *Advanced → Recent Deliveries* (status code); logs for the delivery. Paused → resume, then redeliver |
| Comment says AvivOps could not review this commit | `fatal` job: e.g. Anthropic key rejected (401), an engine bug | Logs for the `job_id` (error type and stack frames). Key → [rotate it](#rotating-secrets). Then push again or redeliver |
| Comment shows a degraded or rule-based fallback notice | An engine stage failed (Anthropic 5xx/429, refusal, schema) | Usually transient: push again. Repeated → logs for `degraded` |
| GitHub deliveries show 502 | Pod restarting (deploy, `Recreate`) or not Ready | Wait for the rollout; redeliver |
| GitHub deliveries show 503 | Queue full | Redeliver later |
| GitHub deliveries show 401 | Webhook secret mismatch between the App and Secret Manager | [Rotate the webhook secret](#rotating-secrets) so both match |
| `deploy` red at "Smoke test the image to be pushed" | The image fails a container check (nothing was pushed or deployed) | Read the step's output; reproduce with `docker build --platform linux/amd64 -t avivops:dev . && deploy/smoke-test.sh avivops:dev` |
| `deploy` red after the push | Live: rollout not Ready within 5 min (crash at start, image pull); Helm went back to the previous revision. Or HTTPS not stable, or the cluster isn't what Git says (step *Verify*) | `helm history avivops -n avivops`; `kubectl -n avivops get pods`, `describe`, `logs`. Then [a deploy that fails while live](#failed-deploy) |
| `infra / plan`, `infra-apply` or `drift` red | Terraform | [Infrastructure](#infrastructure-terraform) |
| `another operation (install/upgrade/rollback) is in progress` | A job was killed during an upgrade; the release is stuck in `pending-…` | [Repair the release](../../../deploy/helm/avivops/README.md#repair-a-stuck-release) |
| `e2e` red at the declared state | The cluster isn't what Git says, e.g. after a manual pause or resume | *Actions → deploy → Run workflow* puts Git's state back |
| `e2e` red at the token check | `E2E_GITHUB_TOKEN` missing or expired | [E2E token renewal](#e2e-token-renewal). Nothing was resumed |
| `e2e` red at the resume | New LB not stable within 15 min (M9.7: a 404 from the default backend) | `restore` pauses again; re-run *Actions → e2e* later |
| `e2e` red in the runner | Review didn't arrive, or arrived with a notice | The run's summary links the sandbox PR; logs for that PR |
| **`restore` job red** | The pause failed (**the LB may still be up**), or Helm couldn't do it and `kubectl` did | `deploy/workload.sh pause`, then `gcloud compute forwarding-rules list` (empty). Still red: [repair the release](../../../deploy/helm/avivops/README.md#repair-a-stuck-release) |
| A `deploy` run was replaced while waiting | A manual `e2e` queued behind a running run (shared concurrency group) | *Actions → deploy → Run workflow* |
| Ingress up but HTTPS errors for minutes | A new LB spreading (~5–10 min); or the certificate not `ACTIVE` | Wait; `kubectl -n avivops get managedcertificate`; `gcloud compute ssl-certificates list` |

## Rotating secrets

The pod reads `versions/latest` of each Secret Manager secret **when it starts**. So: add a version, then start a new pod (live: `kubectl -n avivops rollout restart deploy/avivops`; paused: the next resume or deploy uses it). Never put a value on a command line: read it from a file or stdin (`--data-file=-`, paste, Ctrl-D).

| Secret | Steps |
|---|---|
| Anthropic key (`anthropic-api-key`) | New key in the Anthropic Console → `gcloud secrets versions add anthropic-api-key --data-file=-` → restart (if live) → check one review (or the next E2E) → revoke the old key |
| GitHub App private key (`github-app-private-key`) | App settings → *Generate a private key* → `gcloud secrets versions add github-app-private-key --data-file=<downloaded .pem>` → restart → check → delete the old key in the App settings, then the downloaded file |
| Webhook secret (`github-webhook-secret`) | `openssl rand -hex 32 > ~/.avivops/webhook_secret` → `gcloud secrets versions add github-webhook-secret --data-file=$HOME/.avivops/webhook_secret` → restart → paste the same value into the App's webhook settings. Deliveries between the two steps get 401: redeliver them |

Old versions can be disabled afterwards: `gcloud secrets versions disable <n> --secret=<name>`.

### Adding a secret

The secret must exist **before** its PR: `infra / plan` checks every listed secret in Secret Manager, and the pod can't start without a value. So you create it, and the PR imports it. (Checked offline in M17; not yet done for real.)
1. Create it and add the value (from stdin or a file, never on the command line):
   ```bash
   gcloud secrets create <name> --replication-policy=automatic
   ```
   ```bash
   gcloud secrets versions add <name> --data-file=-
   ```
2. One PR with:
   - `infra/production/secrets.tf`: the name in `local.secrets`, and an `import` block (`to = google_secret_manager_secret.avivops["<name>"]`, `id = "projects/aviv-517610/secrets/<name>"`);
   - `.github/workflows/infra.yml`: the name in the list of *The planner can't write or read secret values*;
   - the chart: `values-production.yaml`, `values.schema.json`, `secretproviderclass.yaml`, and a `…_FILE` variable in `deployment.yaml`;
   - the setting in `src/avivops/`, and the three tests that name the secrets (they fail until you add it).
3. The plan must say *1 to import, 1 to add, 0 to change, 0 to destroy* (the one to add is the pod's read access). Merge.
4. Remove the `import` block in any later PR.

## Redelivering webhooks

GitHub App settings → *Advanced → Recent Deliveries* → pick the delivery → *Redeliver* (the workload must be live). A redelivery keeps the same delivery ID. The service records an ID only once it has handled it (queued, ignored or not allowed), so a delivery that never reached it (paused, 502) or got a 503 is accepted when redelivered. One it already handled is answered `duplicate` until the pod restarts (the record is in memory). To force a fresh review instead, push a new commit, or close and reopen the PR (`reopened` reviews only if the head commit has no AvivOps review yet).

## Certificate renewal

The Google-managed certificate (expires **2027-01-28**) lasts 45 days. Google starts renewing those [about 15 days before expiry](https://docs.cloud.google.com/load-balancing/docs/ssl-certificates/google-managed-certs), **only while the LB is up**. The workload is normally paused, so this comes back about every 45 days. Two ways:

**Renew it** with a live window in the last 15 days (≈ $1 a day):
1. A PR with `live: true` (not `workload.sh resume`: the next deploy would pause it again).
2. Leave it up, and check `gcloud compute ssl-certificates list` for a later `EXPIRE_TIME`. Google gives no duration and says it can take days. `avivops-left-running` emails after 4 h, as expected.
3. Renewed → a PR with `live: false`, and the new dates in [Dates](#dates). Not renewed after 3 days → look for the cause before paying for more.

**Or let it expire**, if nobody needs the service for a while. Nothing is served while paused anyway, but every deploy's E2E fails until there is a valid certificate, and the next resume takes 60–90 minutes more.

> **Next: a live window between 2027-01-14 and 2027-01-27.** No renewal has been done yet, so afterwards note here how long it took, and put the new expiry and the next window (its last 15 days) in [Dates](#dates). It should also bring the first `avivops-left-running` email at the 4 h threshold.

If a resume ever finds the certificate expired or `FAILED_NOT_VISIBLE`: wait up to ~60–90 min for re-provisioning, or `kubectl -n avivops delete managedcertificate avivops`, then *Actions → deploy → Run workflow*, which creates it again. That run may go red first: it waits only 15 minutes for HTTPS.

## E2E token renewal

Before **2027-03-15**: create a new fine-grained token the same way (checklist G8: only `avivops-sandbox`, Contents and Pull requests R/W, 90 days), save it to `~/.avivops/e2e_token` (`chmod 600`), then:

```bash
gh secret set E2E_GITHUB_TOKEN --env production --repo avivamidor1/intelligent-pr-review-assistant < ~/.avivops/e2e_token
```

Check it (one free GitHub read; no service call, nothing created):

```bash
E2E_GITHUB_TOKEN_FILE=~/.avivops/e2e_token E2E_REPO=avivamidor1/avivops-sandbox E2E_APP_CLIENT_ID=Iv23linHMZIiCHxJJEho AVIVOPS_URL=https://api.avivops.com uv run python tests/e2e/run_e2e.py --check-token
```

Then revoke the old token on GitHub and note the new expiry in checklist G8.

## Fire drill (re-test the error alert, free)

Write one synthetic ERROR entry as the `avivops` container (`gcloud logging write` can't set the resource, so this calls the Logging API with your login). An email about `avivops-error-logged` should arrive within ~5 minutes, if the policy is more than ~15 minutes old. The alert closes on its own after a day.

```bash
curl -sS -X POST "https://logging.googleapis.com/v2/entries:write" -H "Authorization: Bearer $(gcloud auth print-access-token)" -H "Content-Type: application/json" -d '{"entries":[{"logName":"projects/aviv-517610/logs/avivops-drill","resource":{"type":"k8s_container","labels":{"project_id":"aviv-517610","location":"us-central1","cluster_name":"avivops","namespace_name":"avivops","pod_name":"m10-drill","container_name":"avivops"}},"severity":"ERROR","jsonPayload":{"message":"fire drill: synthetic ERROR entry, not a real failure","drill":true}}]}'
```

It prints `{}`. Check: `gcloud monitoring alerts list`.
