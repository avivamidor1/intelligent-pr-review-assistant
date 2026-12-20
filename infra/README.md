# infra/ — Terraform for AvivOps (Phase 2)

Terraform describes the backend's GCP resources ([02 D14–D20](../docs/avivops/phase-2/02-architecture.md)). Kubernetes objects are Helm's (M15–M16), never Terraform's. Two roots, one state bucket:

| Root | Holds | Applied by | Planned by | State |
|---|---|---|---|---|
| [`bootstrap/`](bootstrap/) | the state bucket; the APIs CI auth needs; the WIF pools and providers; the three CI service accounts and **every grant to them** | **you**, from your laptop (rarely) | you, locally (not CI: D20 as amended) | `gs://aviv-517610-tfstate/bootstrap/` |
| `production/` (M13) | APIs, Artifact Registry, the cluster, secrets + their IAM, the static IP, the DNS record, the alert policies | CI (`github-terraform`) on merge (M14) | CI (`github-planner`) on PRs, and you | `gs://aviv-517610-tfstate/production/` |

Pinned: Terraform **1.17.3** (`required_version`), `hashicorp/google` **8.12.0** (exact, plus the committed `.terraform.lock.hcl` with hashes for `darwin_arm64` and `linux_amd64`). Upgrades are a PR that moves the local and CI versions together. Policy tests: [`tests/avivops/test_infra_policy.py`](../tests/avivops/test_infra_policy.py) (offline, in CI's `lint-test`).

## Bootstrap: what's in it ([06-m12-plan.md](../docs/avivops/phase-2/06-m12-plan.md))

| Identity | WIF pool / provider (one provider per pool) | Admitted tokens | Roles |
|---|---|---|---|
| `github-deployer` (Phase 1, imported unchanged) | `github` / `github-actions` | repository ID, `main`, environment `production`, `deploy.yml` or `e2e.yml` | `container.developer`; AR `writer` on the `avivops` repository |
| `github-terraform` | `github-terraform` / `github-terraform` | repository ID, `main`, environment `production`, `job_workflow_ref` = `infra.yml@refs/heads/main` | `serviceusage.serviceUsageAdmin`, `container.clusterAdmin`, `compute.publicIpAdmin`, `monitoring.alertPolicyEditor`, `dns.admin`, custom `avivopsSecretObjectAdmin` (secrets and their IAM, **no secret values**); AR `admin` on the `avivops` repository only; `objectAdmin` on the state bucket |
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
3. After the merge, from `main`: `terraform apply bootstrap.tfplan` (re-plan first if `main` moved), then `terraform plan` → *No changes*.

Credentials: Application Default Credentials (`gcloud auth application-default login`; quota project `aviv-517610`). State is locked in GCS during plan/apply. Never commit `*.tfstate*`, `*.tfplan` or `.terraform/` (ignored).

## How it was set up (M12.4, once)

`gcloud services enable cloudresourcemanager.googleapis.com` → ADC login → `terraform init` (no backend yet, local state) → `plan` = 11 to import, 26 to add, 0 to change, 0 to destroy → `apply` → `backend.tf` added → `terraform init -migrate-state` → local state removed → `plan` = no changes. The `import` blocks were then removed (their IDs are in [05](../docs/avivops/phase-2/05-m11-plan.md#import-ids-28)).

## Known, accepted limits

- **Project Owners and Editors can reach the state** through the bucket's default convenience bindings, and any Editor can act as the CI service accounts (`iam.serviceAccounts.actAs`), including the Compute Engine default SA (`roles/editor`). The state holds no secret values. Root fix (outside Phase 2): replace that SA's `roles/editor` (06, 5b).
- **CI can't create a new cluster or Artifact Registry repository** (no `actAs` on the node SA; the AR role is on the existing repository only). A rebuild adds what's needed in a bootstrap PR or applies production locally.
- **Rebuild order** ([04 §6](../docs/avivops/phase-2/04-manual-prerequisites.md#6-rebuild-from-nothing-for-reference)): enable `cloudresourcemanager`; apply bootstrap (its repository-level grants fail until the repository exists); apply production; **re-apply bootstrap**.
