# infra/ — Terraform for AvivOps

Terraform describes the backend's GCP resources ([02 D14–D20](../docs/avivops/phase-2/02-architecture.md)). Kubernetes objects are Helm's (M15–M16), never Terraform's. Two roots, one state bucket:

| Root | Holds | Applied by | Planned by | State |
|---|---|---|---|---|
| [`bootstrap/`](bootstrap/) | the state bucket; the APIs CI auth needs; the WIF pools and providers; the three CI service accounts and **every grant to them** | **you**, from your laptop (rarely) | you, locally (not CI: D20 as amended) | `gs://aviv-517610-tfstate/bootstrap/` |
| [`production/`](production/) | APIs, Artifact Registry, the cluster, secrets + their IAM, the static IP, the DNS record, the alert policies | CI (`github-terraform`) on merge | CI (`github-planner`) on PRs and weekly | `gs://aviv-517610-tfstate/production/` |

Pinned: Terraform **1.17.3** (`required_version`), `hashicorp/google` **8.12.0** (exact, plus the committed `.terraform.lock.hcl` with hashes for `darwin_arm64` and `linux_amd64`). Upgrades are a PR that moves the local and CI versions together. Policy tests: [`tests/avivops/test_infra_policy.py`](../tests/avivops/test_infra_policy.py) (offline, in CI's `lint-test`).

## Bootstrap: what's in it ([06-m12-plan.md](../docs/avivops/phase-2/06-m12-plan.md))

| Identity | WIF pool / provider (one provider per pool) | Admitted tokens | Roles |
|---|---|---|---|
| `github-deployer` (Phase 1, imported unchanged) | `github` / `github-actions` | repository ID, `main`, environment `production`, `deploy.yml` or `e2e.yml` | `container.developer`; AR `writer` on the `avivops` repository |
| `github-terraform` | `github-terraform` / `github-terraform` | repository ID, `main`, environment `production`, `job_workflow_ref` = `infra.yml@refs/heads/main` | `serviceusage.serviceUsageAdmin`, `container.clusterAdmin`, `compute.publicIpAdmin`, `compute.viewer`, `monitoring.alertPolicyEditor`, `dns.admin`, custom `avivopsSecretObjectAdmin` (secrets and their IAM, **no secret values**); AR `admin` on the `avivops` repository only; `objectAdmin` on the state bucket |
| `github-planner` | `github-planner` / `github-planner` | repository ID, `job_workflow_ref` = `infra.yml@…` (any ref) | read-only: `serviceusage.serviceUsageViewer`, `artifactregistry.reader`, `container.clusterViewer`, `secretmanager.viewer`, `compute.viewer`, `dns.reader`, `monitoring.alertPolicyViewer`; `objectViewer` on the state bucket |

Rules (enforced by the policy tests): non-authoritative `_iam_member` only (no `_iam_policy`/`_iam_binding`); no service-account keys; no secret versions; `prevent_destroy` on the bucket, pools, providers, service accounts and the custom role; each service account trusts only its own pool; no basic role for the planner; no email address anywhere in `infra/`.

## Changing bootstrap (you)

1. A PR with the change. CI runs the policy tests; **CI does not plan bootstrap**.
2. Before merging: plan it locally and record the result in the PR:
   ```bash
   cd infra/bootstrap
   terraform init
   terraform plan -out=bootstrap.tfplan
   ```
   Review it: any `destroy` or `replace` stops you.
3. After the merge, from `main`: `terraform apply bootstrap.tfplan` (re-plan first if `main` moved), then `terraform plan` → *No changes*. **Exception:** if CI is failing because a role is missing, apply it from the reviewed, green PR *before* merging, then re-run the failed jobs; merged first, that merge's own apply fails too.

Credentials: Application Default Credentials (`gcloud auth application-default login`; quota project `aviv-517610`). State is locked in GCS during plan/apply. Never commit `*.tfstate*`, `*.tfplan` or `.terraform/` (ignored).

## How it was set up (M12.4, once)

`gcloud services enable cloudresourcemanager.googleapis.com` → ADC login → `terraform init` (no backend yet, local state) → `plan` = 11 to import, 26 to add, 0 to change, 0 to destroy → `apply` → `backend.tf` added → `terraform init -migrate-state` → local state removed → `plan` = no changes. The `import` blocks were then removed (their IDs are in [05](../docs/avivops/phase-2/05-m11-plan.md#import-ids-28)).

## Production: what's in it ([07-m13-plan.md](../docs/avivops/phase-2/07-m13-plan.md))

Imported in M13.5 (20 imported, 0 changed); nothing was created. One file per area:

| File | Resources | Guards |
|---|---|---|
| `apis.tf` | the 7 APIs the resources use | `disable_on_destroy = false` |
| `registry.tf` | Artifact Registry `avivops` and its two cleanup policies (keep the 15 newest; delete older than 30 days) | `prevent_destroy` |
| `cluster.tf` | the Autopilot cluster `avivops`: only Autopilot, network, `REGULAR`, the nightly maintenance window (01:00–05:00 UTC), the Secret Manager add-on are declared; everything else is GKE's | `deletion_protection = true`, `prevent_destroy` |
| `secrets.tf` | the 3 secret **objects** and `secretAccessor` for the pod's KSA principal; **no values** (no versions) | `prevent_destroy` on the secrets |
| `network.tf` | `avivops-ip`, the `api` A record; the zone `avivops-com` is only read | `prevent_destroy` |
| `monitoring.tf` | the 3 alert policies, read from [`deploy/monitoring/alert-*.json`](../deploy/monitoring/) with `jsondecode`; the channel by ID from `terraform.tfvars` | — (the plan guard) |

**A new secret** is created by you and imported by the PR: [steps](../docs/avivops/phase-1/runbook.md#adding-a-secret). Edit an alert policy in its JSON file, not in HCL. A new key in a JSON file must also be read by `monitoring.tf` (a test fails until it is).

## Changing production (through a PR, since M14)

1. **Open a PR** with the change. The required check **`infra / plan`** ([`infra.yml`](../.github/workflows/infra.yml)) checks the format, validates both roots, plans production as `github-planner` (read-only, no state lock) and runs the guard. Read the plan in the check's log; its summary lists addresses and actions only.
2. **Merge.** [`deploy.yml`](../.github/workflows/deploy.yml) runs CI, then `infra-apply` (as `github-terraform`: a fresh plan with the state lock, the guard, then exactly that saved plan; no changes → nothing is applied), then the app deploy and its E2E, if the app or the chart changed too. A failed apply stops the deploy. When a check or an apply is red: [runbook](../docs/avivops/phase-1/runbook.md#infrastructure-terraform).

What counts as an infrastructure change is one list, [`changed.sh`](changed.sh): `infra/**`, `deploy/monitoring/**` (the alert JSON files) and `infra.yml` itself. Other PRs only get the format check, in seconds. A manual run of *deploy* always re-applies `main`.

**The guard** ([`check_plan.py`](check_plan.py)) refuses any delete, replace or forget, on the PR and again before the apply. If one is really intended: a PR that removes the resource's guards, then you plan and apply it locally before the merge.

**Drift:** [`drift.yml`](../.github/workflows/drift.yml) plans production every Monday (06:17 UTC, or by hand) and fails if it differs from `main`; it never applies. It only sees what the code declares. To bring production back to the code, run *deploy* by hand; to keep the change, put it in the code. GitHub switches schedules off after 60 days without repository activity: re-enable it in the Actions tab.

**Locally** (reading, or an intended delete): `terraform init`, then `terraform plan -lock=false` in `infra/production`. If CI fails with a permission error, add the role in `bootstrap/` (above); if a cancelled apply left the state locked, `terraform force-unlock <id>`.

## Known, accepted limits

- **The secrets' label `app: avivops` is not managed** (M13.3): declaring it after an import plans an in-place update (labels are non-authoritative, and an import leaves them empty in state). Managing it later is a small PR whose plan shows that one-time update.
- **`prevent_destroy` doesn't cover a removed block** (it leaves with the block); the plan guard refuses it, on the PR and before the apply.
- **Fork PRs may get no OIDC token** (GitHub's docs don't say; Dependabot's do, seen in M17). Then only the plan is skipped, with a notice; the merge plans again, with the guard. Any other run without a token fails.
- **Project Owners and Editors can reach the state** through the bucket's default convenience bindings, and any Editor can act as the CI service accounts (`iam.serviceAccounts.actAs`), including the Compute Engine default SA (`roles/editor`). The state holds no secret values. Root fix (outside Phase 2): replace that SA's `roles/editor` (06, 5b).
- **CI can't create a new cluster or Artifact Registry repository** (no `actAs` on the node SA; the AR role is on the existing repository only). A rebuild adds what's needed in a bootstrap PR or applies production locally.
- **Rebuild order** ([04 §6](../docs/avivops/phase-2/04-manual-prerequisites.md#6-rebuild-from-nothing-for-reference)): enable `cloudresourcemanager`; apply bootstrap (its repository-level grants fail until the repository exists); apply production; **re-apply bootstrap**.
