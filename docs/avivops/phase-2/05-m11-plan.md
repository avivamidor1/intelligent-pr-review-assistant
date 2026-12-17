# 05 — M11 plan (Step B): baseline & inventory

> Written 2026-12-18 · **Status: approved 2026-12-18, decisions 1–7 as written; in progress.**
> Branch: `avivops/m11-baseline-inventory` (from `main` at `72933eb`).
> **M11 is read-only.** Against GCP and the cluster it runs only `describe`, `list`, `get-iam-policy` and `kubectl get`. Nothing is created, changed or deleted, and nothing is billed.

## Goal
M12 and M13 write Terraform `import` blocks that must match the live project **exactly**, or the first plan shows changes (or a replacement). M11 gives them verified facts: the tools installed at pinned versions, every resource in [01 §2](01-assessment.md#2-inventory-what-exists-and-who-created-it) confirmed or corrected with its identifier and the settings Terraform must reproduce, and a list of every difference from 01.

Deliverables: Terraform and Helm installed and their versions recorded; the inventory below (filled in by M11.2); the differences from 01 (M11.3), with 01 corrected; the inputs for M12/M13 Step B (M11.4); docs, roadmap status, one PR.

## Starting point (checked 2026-12-18, local and free)
- `main` = `origin/main` = `72933eb`; working tree clean; **843 passed**, `ruff check .` clean (re-run on this branch).
- **Installed:** Google Cloud SDK 595.0.0 with components `core`, `beta` 2026.12.04, `gke-gcloud-auth-plugin`, `kubectl` (client 1.36.7), `gsutil`, `bq`. **Not installed:** `alpha`, Terraform, Helm. Homebrew 7.0.21. `gcloud` project = `aviv-517610`; kube context = `gke_aviv-517610_us-central1_avivops` (no `get-credentials` needed).
- **Correction to the M10 note:** M10's starting point said the alert policies and the channel couldn't be listed because `alpha`/`beta` weren't installed. That was true at the start of M10, but M10.3 then **installed `beta`** (the channel needed it) and listed the policies with the **GA** `gcloud monitoring policies list`. Both are possible today without installing anything.
- **Latest stable releases** (checked today from HashiCorp's checkpoint API, GitHub releases and the Terraform Registry):

  | Tool | Latest stable | Released | Notes |
  |---|---|---|---|
  | Terraform | **1.17.3** | 2026-12-02 | Not in Homebrew core any more (since the licence change): installed from HashiCorp's tap `hashicorp/tap/terraform` |
  | Helm | **4.3.3** | 2026-12-06 | Homebrew core has 4.3.3. The 3.x line is still patched (3.22.2, same day), but D21 uses Helm 4's `--rollback-on-failure` |
  | Google provider `hashicorp/google` | **8.12.0** | 2026-11-17 | Recorded for M12; pinned there in `required_providers` and the committed `.terraform.lock.hcl` |

## Decisions (for your approval)

1. **Versions (README Q2): Terraform 1.17.3 and Helm 4.3.3**, exactly.
   - **Local:** `brew tap hashicorp/tap`, `brew install hashicorp/tap/terraform`, `brew install helm`, then `brew pin terraform helm` so a routine `brew upgrade` can't move them. If brew offers a different version than the table on the day you install, we stop and re-decide (not take whatever brew has).
   - **Where the pins land later:** `required_version = "1.17.3"` (exact) in both Terraform roots (M12/M13); the same exact version in CI's setup step (M14); Helm 4.3.3 in CI (M15). Exact rather than `~>`: the laptop (bootstrap, imports) and CI write the same state, so they move together, by PR.
   - **Recorded in:** this plan, and a "Tool versions" table in the Phase 2 README (the one place M12–M16 look up).
   - *Alternative:* the zip from `releases.hashicorp.com`, checked against `SHA256SUMS` and its signature. More steps for the same binary; the tap is HashiCorp's own.

2. **Alert policies and the channel: `gcloud`, no new component, no console.** The GA `gcloud monitoring policies list/describe` reads the policies; the already-installed `beta` reads the channel. The channel is read **only with an explicit `--format` projection** (`name`, `displayName`, `type`, `enabled`), never its `labels`, which hold the email address.
   - *Alternatives:* installing `alpha` (not needed: nothing here uses it); the console (nothing reviewable to record); the REST API with `curl` and a `fields=` mask (works, but gcloud does the same with the auth already set up).

3. **Who runs what:** you run the installs (M11.1, on your machine). **I run the read-only inventory commands** (M11.2) with your existing `gcloud` login, as I verified things read-only in M10. Your approval of this plan approves exactly the command list in [Inventory commands](#inventory-commands); anything outside it I ask first. Every command is free.

4. **Where the results go:**
   - **Committed:** the summary tables in this file (identifiers, settings Terraform must reproduce, differences). Names and IDs only.
   - **Not committed:** the raw `describe` / `get -o yaml` output, saved under `~/.avivops/m11-inventory/` (a new folder, `chmod 700`) so M12 and M13 can read it without re-running everything. Raw output contains things that don't belong in a public repository even when they aren't secret (IAM `etag`s, the cluster endpoint and CA certificate, the `kubectl` last-applied annotations).

5. **Personal data and secrets stay out, by construction:**
   - project IAM is read **filtered to service-account and `principal…` members** (the owner binding, which names you, is never printed);
   - the channel without `labels` (decision 2); the domain registration only as `state`, `expireTime` and the renewal method (no contacts);
   - secrets: `describe` and `get-iam-policy` only, and version **metadata** (number, state, date); never `versions access`;
   - Kubernetes `Secret` objects: names and types only (`kubectl get secrets`), never `-o yaml`.
   - Before each commit, a grep of the diff for `@` that isn't an `iam.gserviceaccount.com` address, and for anything that looks like a key or token.

6. **Scope of "what Terraform must reproduce":** for each resource, the fields that would show as a change or a replacement if the code left them out or got them wrong (e.g. the cluster's release channel, network, secret replication, the provider's mapping and condition, the IP's tier). Read-only/output fields (creation time, status, fingerprints) are recorded only where they prove "unchanged" later (cluster `createTime`, IP address, policy IDs, certificate expiry).

7. **01 is corrected in place** (M11.3), with each correction marked "verified 2026-12-18 (M11)". The approved decisions (02, P1–P9) aren't touched. If the inventory contradicts a decision (e.g. a setting that makes an import impossible as planned), I stop and report it instead of editing around it.

## Inventory commands
All `gcloud` commands use `--project aviv-517610`; region `us-central1`. Raw output goes to `~/.avivops/m11-inventory/<area>.yaml`.

| Area | Commands (read-only) | What M12/M13 need from it |
|---|---|---|
| Project | `projects describe` (`projectNumber`, `lifecycleState`) | the number in principals |
| APIs | `services list --enabled` | which of 01's ten are on; which others are on (auto-enabled by GKE etc.: recorded, not managed) |
| Artifact Registry | `artifacts repositories describe avivops`; `artifacts repositories get-iam-policy avivops` | format, mode, cleanup policies and dry-run flag, labels, KMS; `github-deployer`'s repository-level writer binding |
| Cluster | `container clusters describe avivops --location us-central1` | Autopilot, location, release channel, network/subnetwork, IP allocation, private/endpoint config, Secret Manager add-on, Workload Identity pool, logging/monitoring components, maintenance policy, labels, binary authorization, `createTime`, versions |
| Secrets | `secrets list`; `secrets describe` ×3; `secrets get-iam-policy` ×3; `secrets versions list` ×3 (metadata only) | replication, labels/annotations, rotation/expiry; the KSA principal's `secretAccessor` bindings; that each has an enabled version |
| Static IP | `compute addresses describe avivops-ip --global` | address, type, IP version, tier, status |
| DNS | `dns managed-zones describe avivops-com`; `dns record-sets list --zone avivops-com` | zone DNS name and visibility (data source); the `api` A record (TTL, value); no CAA records |
| Domain | `domains registrations describe avivops.com --format='value(state,expireTime,managementSettings.renewalMethod)'` | 04 P-4 (auto-renew), nothing more |
| WIF | `iam workload-identity-pools list/describe github`; `… providers list/describe github-actions` | pool settings; the provider's issuer, audiences, **attribute mapping and condition**, exactly |
| Service accounts | `iam service-accounts list`; `describe github-deployer@…`; `keys list --managed-by=user`; `get-iam-policy` | display name/description; no user keys; the `workloadIdentityUser` binding for the WIF principal set |
| Project IAM | `projects get-iam-policy` with `--flatten bindings[].members` and a filter on `serviceAccount:` / `principal` members | `github-deployer`'s project roles (`container.developer`) and any other non-Google binding |
| Monitoring | `monitoring policies list/describe` ×3; `beta monitoring channels list` (projection only); `logging metrics list` | the three policy IDs and every field vs `deploy/monitoring/*.json`; the channel ID; no log-based metrics |
| GKE-owned (record only) | `compute ssl-certificates list`; `forwarding-rules list`; `backend-services list`; `health-checks list`; `network-endpoint-groups list`; `firewall-rules list --filter=name~^k8s` | proof they're GKE's, the certificate expiry, nothing up while paused |
| Kubernetes | `kubectl get ns avivops -o yaml`; `kubectl -n avivops get sa,secretproviderclass,deploy,backendconfig,svc,managedcertificate,frontendconfig,ingress -o yaml`; `kubectl -n avivops get all,secrets,configmaps` (names only) | each object's labels/annotations (the M16 adoption must add Helm's), the live Deployment vs `30-deployment.yaml`, no `helm.sh/release.v1` secrets yet, state = paused |

## Subtasks (in order)

| # | Who | Subtask | Output | Depends on |
|---|---|---|---|---|
| **M11.0** | me | Commit this plan. | this file | your approval |
| **M11.1** | you, guided | **Install** Terraform 1.17.3 and Helm 4.3.3 (decision 1); I check `terraform version` / `helm version`. Record them here and in the README's "Tool versions"; 01 §4's "no local Terraform or Helm" corrected. | notes here, README | M11.0 |
| **M11.2** | me, read-only | **Inventory** (the command list above); raw output to `~/.avivops/m11-inventory/`; the summary tables in this file. | [Inventory](#inventory-filled-in-by-m112) | M11.0 |
| **M11.3** | me | **Reconcile** 01 with the inventory: a differences table here; 01 §2 corrected (decision 7); 04 P-4 updated with the domain's renewal setting. | this file, 01, 04 | M11.2 |
| **M11.4** | me | **Inputs for M12/M13 Step B:** per resource, the import ID and the exact values its block must carry (checked against the `hashicorp/google` 8.12.0 docs), and the open questions they raise (e.g. which root owns `github-deployer`'s **repository-level** AR binding when the repository itself is in `production`; the `job_workflow_ref` mapping). | this file | M11.3 |
| **M11.5** | me | **Docs and PR:** README status and tool versions, roadmap M11 ✅ as built, links checked, PR-readiness (pytest, ruff, the personal-data grep), push, one PR; then the M12 hand-off prompt. | docs, PR | M11.4 |

After each subtask: `uv run pytest`, `uv run ruff check .`, one commit, a short report, then I wait for your "continue". M11 adds no code, so the suite should stay at 843.

## Acceptance criteria
- `terraform version` = 1.17.3 and `helm version` = v4.3.3 locally; both pinned in brew; recorded in the README.
- Every resource in 01 §2.1–2.2 confirmed or corrected, with its identifier and the settings its Terraform block must reproduce.
- The WIF provider's mapping and condition, `github-deployer`'s bindings (project, repository, service-account level), the secrets' IAM, the AR cleanup policy and the three alert policy IDs recorded exactly.
- Every difference from 01 listed, and 01 corrected.
- Nothing in GCP or the cluster changed (the commands are read-only by verb); no personal data or secret value in the diff; 843 passed, `ruff check .` clean.

## Cost
Nothing. `describe`/`list`/`get-iam-policy` calls are free, the installs are local, and the workload stays paused (the static IP's ≈ $0.24/day runs anyway).

## Risks
- **A raw output leaks into the repository.** Mitigated: it's written outside the repository, and decision 5's grep runs before every commit.
- **The live state differs from what Phase 1 recorded** (e.g. a default GKE changed since M6). That's what M11 is for: the difference is recorded; if it affects an approved decision, I stop and ask.
- **Brew offers another version on install day.** We stop and re-decide (decision 1).

## Out of scope
Any Terraform or Helm code (M12, M13, M15); enabling an API (e.g. Billing Budget, to read the budget: it stays manual, P6); `kubectl diff` or any server-side dry run; the certificate-renewal window (from 2026-12-29).

---

## Implementation notes

### M11.1: tools installed (you, 2026-12-18)
- You ran `brew tap hashicorp/tap`, checked `brew info` (terraform 1.17.3, helm 4.3.3: as planned), then `brew install hashicorp/tap/terraform helm` and `brew pin terraform helm`.
- **Checked by me:** `terraform version` → `Terraform v1.17.3 on darwin_arm64`; `helm version` → `v4.3.3` (Go 1.27.4, Kubernetes client 1.37; `GitTreeState:"dirty"` is how Homebrew's source build reports itself, not a local change); `brew list --pinned` → `helm`, `terraform`.
- Recorded in the README's [Tool versions](README.md#tool-versions-pinned-m111) table; 01 §4's "no local Terraform or Helm" corrected.

## Inventory (filled in by M11.2)
*Empty until M11.2.*

## Differences from 01 (filled in by M11.3)
*Empty until M11.3.*

## Inputs for M12/M13 (filled in by M11.4)
*Empty until M11.4.*
