# 09 — M15 plan (Step B): Helm chart (offline)

> Written 2026-12-22 · **Status: approved 2026-12-22, decisions 1–7 as written** (decision 5: the chart checks run in `lint-test`).
> Branch: `avivops/m15-helm-chart` (from `main` at `9d77b07`).
> **Nothing in M15 touches the cluster.** `deploy/deploy.sh` and `deploy/k8s/` stay in use until M16. Kept proportionate for a solo project, as M12.0b–M14 were.

## Goal
A chart in `deploy/helm/avivops/` that renders exactly the objects in `deploy/k8s/10`–`60`, with the paused/live state as a value declared in Git, tested offline the way the manifests are today.

Acceptance (roadmap M15): `helm lint --strict` clean; the ported policy tests pass on the live and the paused rendering; the equivalence test passes; the names shared with Terraform match.

## Starting point (checked 2026-12-22, read-only and free)
- `main` = `origin/main` = `9d77b07`, clean. 933 tests pass, `ruff check .` clean. M14.8 recorded (first commit of this branch).
- Helm 4.3.3 installed locally and pinned in Homebrew. CI has no Helm yet.
- `ci.yml`'s `lint-test` takes about 30 s. Required checks: `lint-test`, `image`, `infra / plan`.
- `azure/setup-helm` latest release **v5.1.0** (2026-11-09) = commit `2f5e7bc67f1f9972ab16657bb795f36d8f04de0e`, Node 24. It downloads from `get.helm.sh`; `checksum-policy: required` makes it fail if the published SHA-256 is missing.

## Findings (Helm 4.3.3, throwaway charts, offline)
| # | Finding | Consequence |
|---|---|---|
| F1 | Today's eight manifests, used as templates unchanged, render to the same objects once parsed. `helm template` doesn't add Helm's ownership label or annotations | The equivalence test can demand equality, with one listed exception (`keep`) |
| F2 | `live: "false"` (a string) counts as **true** in a template | It would start the load balancer. A schema must require a boolean |
| F3 | An unquoted `244378688` renders as `2.44378688e+08`, even through `quote` | The schema must require a string |
| F4 | With only the template function `required`, `helm lint --strict` **passes** without a tag (a warning); with the tag required in `values.schema.json`, `lint` and `template` both fail | Require it in the schema |
| F5 | With a string tag in the schema, `--set image.tag=123456789012` fails (*got number, want string*); `--set-string` works. About 1 commit in 280 has 12 digits and no letter | **M16 must use `--set-string`**, not D21's `--set` |
| F6 | The schema is checked by `install`, `upgrade`, `lint` and `template` (Helm docs). Since 4.3.3 it can't reference external files or URLs | One self-contained file |
| F7 | `helm.sh/resource-policy: keep` also applies to an `upgrade` or `rollback` that would delete the object, not only to `uninstall`; the object is then orphaned (Helm docs) | As wanted for the certificate |
| F8 | Helm orders the custom resources (BackendConfig, FrontendConfig, ManagedCertificate, SecretProviderClass) **after** the Deployment and the Ingress; `deploy.sh` applies them before | No effect while they already exist. Matters for a rebuilt cluster: carried to M16 |

---

## Decisions (approved 2026-12-22)

### Decision 1 — Chart layout
```
deploy/helm/
  avivops/
    Chart.yaml               apiVersion v2, name avivops, version 1.0.0
    values.yaml              safe defaults: live false, logLevel INFO, resources
    values.schema.json       types, required values, no unknown keys
    README.md
    templates/               serviceaccount, secretproviderclass, deployment, backendconfig,
                             service, managedcertificate, frontendconfig, ingress (.yaml)
  values-production.yaml     the declared state
```
- One template per manifest, with its comments. No `_helpers.tpl`, `NOTES.txt` or subcharts: there is one label and one release.
- **Object names stay literal (`avivops`, `avivops-secrets`)**, not derived from the release name: the Secret Manager IAM names the service account, and M16 adopts objects by name.
- `metadata.namespace` is `{{ .Release.Namespace }}`. The Namespace itself isn't in the chart (D21).
- The chart version stays at 1.0.0: the chart isn't published, and the image tag and Git identify a release.

### Decision 2 — Values
| Value | Where | Production value |
|---|---|---|
| `live` | default `false`; stated in production | `false` |
| `logLevel` | default `INFO`; stated in production (R1 edits it) | `INFO` |
| `resources` | default only | 250m CPU, 1Gi memory, 1Gi limit |
| `image.repository` | production | the Artifact Registry path |
| `image.tag` | **nowhere**: passed by the deploy | — |
| `projectId`, `host`, `staticIpName`, `forwardedAllowIps` | production | as in the manifests |
| `githubAppClientId`, `allowedAccountIds` | production | as in the manifests (not secret, already public in `deploy/k8s/`) |
| `secrets.webhookSecret`, `.githubAppPrivateKey`, `.anthropicApiKey` | production | the three Secret Manager **names** |

Probes, ports, security contexts, the grace period, `Recreate` and the file paths stay fixed in the templates. They are policy, not settings.

### Decision 3 — `values.schema.json` is the gate for bad values
- Required: everything in the table without a default, including `image.tag` (`^[0-9a-f]{12}$`). `live` must be a boolean; IDs and addresses must be strings; unknown keys are refused, so a typo such as `lvie: true` fails.
- *Small change from D21's wording:* the tag is required by the schema rather than by the template function `required` (F4). The effect is the same or stricter: no tag, no rendering.
- *Alternative:* `required` calls only. Less to read, but F2 and F3 would pass silently.

### Decision 4 — `live` changes exactly two things
`live: true` renders `replicas: 1` and the Ingress; `live: false` renders `replicas: 0` and no Ingress. Everything else is identical, and a test compares the two renderings to prove it. The ManagedCertificate is always rendered and carries `helm.sh/resource-policy: keep`.

### Decision 5 — The chart checks are part of `lint-test`, not their own job
- **In `lint-test`** (approved). The chart tests are pytest tests, and `lint-test` runs all of pytest, so it needs Helm anyway. A separate `chart` job would repeat the same setup and tests, or need them excluded from the main run. One step is added, `azure/setup-helm` pinned by SHA with `version: v4.3.3` and `checksum-policy: required`; `helm lint --strict` runs inside a test, so the laptop and CI run the same checks.
- **No ruleset change for you**; 04 N-4 is updated to say so.
- *Alternative:* a job `chart`, which shows chart failures under their own name, at the cost of a second setup and a new required check that you add.
- If Helm is missing, the tests **fail** with a clear message. They never skip.

### Decision 6 — Tests
| File | Content |
|---|---|
| `test_helm_chart.py` (replaces `test_k8s_manifests.py`) | Every policy test of today, on the rendered chart for `live: true` and `live: false`. Differences: the expected objects (no Namespace; Ingress only when live), replicas 1 or 0, and "in apply order" goes, because Helm orders objects itself. New: lint; live and paused differ only as in decision 4; `keep` on the certificate and nowhere else; no tag, a bad tag, `live: "false"`, a numeric ID and an unknown key all refuse to render; `values-production.yaml` sets no tag; Helm's version is the same locally, in `ci.yml` and in the test |
| `test_chart_equivalence.py` (**deleted in M16** with `deploy/k8s/`) | The chart rendered live with the manifests' own tag equals `deploy/k8s/10`–`60`, except for the `keep` annotation. Because of this, the policies above still cover the manifests that `deploy.sh` applies. Also keeps the two checks that equality can't cover: the Namespace, and no secret-looking text in the YAML files, comments included |
| cross-layer tests (in `test_helm_chart.py`) | Decision 7 |

Each code subtask gets a mutation check, as in M13 and M14.

### Decision 7 — Names shared with other layers
Read from the `.tf` text, `terraform.tfvars` and the workflows; compared with the values and the rendered chart:
- `projectId` = `project_id`; `staticIpName` = the global address's `name`; the three secret names = `local.secrets`;
- the namespace and ServiceAccount in `workload_principal` = the rendered ones;
- `image.repository` = region, project and `repository_id` from Terraform, and = `IMAGE_REPO` in `deploy.yml`;
- `https://<host>` = `AVIVOPS_URL` in `deploy.yml`, and the host's first label = the Terraform A record's; `githubAppClientId` = `E2E_APP_CLIENT_ID` in `e2e.yml`.

Not checkable offline: the IP **address** in `forwardedAllowIps`, because Google allocates it (04 §6). The test keeps today's fixed value.

---

## Subtasks

| # | Who | Subtask | Output |
|---|---|---|---|
| **M15.0** | me | Commit this plan with your decisions recorded | this file |
| **M15.1** | me | The chart, its schema and `values-production.yaml` (decisions 1–4); `helm lint --strict` and a parsed comparison with `deploy/k8s/` by hand | chart |
| **M15.2** | me | `test_helm_chart.py` replaces `test_k8s_manifests.py`; Helm in `ci.yml`'s `lint-test`; workflow test (decisions 5, 6) | tests, CI |
| **M15.3** | me | `test_chart_equivalence.py` and the cross-layer tests (decisions 6, 7) | tests |
| **M15.4** | me | Docs: chart README, `deploy/k8s/README.md` pointer, 02 D20/D21 notes, 03, 04 N-1/N-4, README. PR-readiness: pytest, ruff, personal-data and secret search on the diff. Push, one PR, check its CI; the M16 hand-off prompt | docs, PR |
| **M15.5** | **you**, then me | Merge. I check read-only that the deploy and E2E passed and the workload is `paused`; results are recorded in M16's first commit | — |

After each code subtask: tests and ruff, one commit, a short report, then I wait for your "continue".

## Cost
Everything up to the merge is free. **The merge runs a deploy and the paid E2E, about $0.02**, because `deploy/**` triggers `deploy.yml`. That deploy still uses `deploy.sh` and `deploy/k8s/`; the chart isn't used.

## Risks
- **The chart drifts from the manifests before M16:** the equivalence test fails on any one-sided edit.
- **`get.helm.sh` is down:** `lint-test` fails, and with it PRs and deploys, since `deploy.yml` calls `ci.yml`. Re-run; the same kind of dependency as setup-uv and setup-terraform.
- **Offline rendering doesn't prove the cluster accepts the objects.** They equal what runs today, and M16.5 does a server dry run before the adoption.

## Out of scope
Any cluster command, `helm install` or `upgrade`, and the adoption (M16); changes to `deploy.sh`, `workload.sh`, `deploy.yml` or `e2e.yml` (M16); app-change gating of the deploy (D20, M16); setting `live: true` (M17).

## Carried forward to M16
- Pass the tag with **`--set-string image.tag=…`** (F5).
- On a rebuilt cluster, Helm creates the Service, Deployment and Ingress before the custom resources they refer to (F8). Decide in M16 Step B whether waiting is enough.
- Move `test_workflows.py`'s two reads of `30-deployment.yaml` (image repository, App client ID) to `values-production.yaml` when `deploy/k8s/` goes.
- Read Dependabot's "OIDC token available" line (08, M14.8).
- App-change gating of the deploy (D20), deferred from M14.

---

## Implementation notes

### M15.1: the chart (me, 2026-12-22)
- `deploy/helm/avivops/` (8 templates, `values.yaml`, `values.schema.json`) and `deploy/helm/values-production.yaml`, as decisions 1–4. The templates come from the manifests with their comments; only comments about `deploy.sh`, the bootstrap tag and the pause commands were rewritten. The chart README follows in M15.4.
- Checked by hand, offline (`KUBECONFIG=/dev/null`): the live rendering equals `deploy/k8s/10`–`60` once parsed, except for the `keep` annotation; the paused one equals the live one without the Ingress and with 0 replicas; `helm lint --strict` is clean for both.
- The schema also refuses `*` in `forwardedAllowIps` and an unknown log level. Nine bad inputs tried (no tag, `latest`, a numeric tag, `live` as a string, a numeric account ID, an unknown key, `*`, `TRACE`, no host): each fails to render. They become tests in M15.2.

### M15.2: chart tests and Helm in CI (me, 2026-12-23)
- `tests/avivops/test_helm_chart.py` replaces `test_k8s_manifests.py`. Every policy runs on the live and the paused rendering (the two Ingress ones on live only), except the two that go with `deploy/k8s/`: the apply order, and the Namespace object, whose check returns in M15.3. The new tests are those of decision 6; the nine bad inputs of M15.1 are among them, each checked for its own schema error, so a failure for another reason doesn't count.
- The tests run Helm without the shell's `HELM_*` variables and with `KUBECONFIG=/dev/null`. Without Helm on the `PATH` they fail, none is skipped.
- `ci.yml`'s `lint-test` gets `azure/setup-helm` v5.1.0, pinned by SHA, with `version: v4.3.3` and `checksum-policy: required`. A workflow test ties that version to `HELM_VERSION` in the chart tests, which also check the local Helm. Dependabot updates the action, not the Helm version.
- Mutation check in throwaway copies: 31 deliberate faults in the templates, values, schema, `ci.yml` and the version constant; all caught.
- Until M15.3's equivalence test, no test covers the content of `deploy/k8s/`. Both land in the same PR.

### M15.3: equivalence and shared names (me, 2026-12-24)
- `tests/avivops/test_chart_equivalence.py`: the live chart, rendered with the manifests' own tag, equals `deploy/k8s/10`–`60` apart from `keep`. It also keeps the Namespace check and the secret-text scan of those files. **M16 deletes this file with `deploy/k8s/`.**
- `test_helm_chart.py` gains the checks of decision 7, reading Terraform with `test_infra_policy.py`'s helpers. Two limits: the A record is compared by its first label only (the zone's domain isn't in the code), and the IP address in `forwardedAllowIps` stays a fixed value in the test.
- Mutation check: 23 one-sided edits (chart, manifests, values, Terraform, workflows); all caught.

### M15.4: docs and PR (me, 2026-12-24)
- New chart README; `deploy/k8s/README.md` points to it; D20 and D21 (02), the roadmap (03), N-1 and N-4 (04) and the phase-2 README updated. The main README mentions the chart; it and the runbook still describe `deploy.sh`, which is what runs until M16.
- M15.5's results are recorded in M16's first commit.

### M15.5: the merge (you, then me read-only, 2026-12-24)
| Run | Result |
|---|---|
| [PR #35](https://github.com/avivamidor1/intelligent-pr-review-assistant/pull/35) | `lint-test`, `image` and `infra / plan` green; merged as `58e4b46d43c6` |
| [deploy 51572698740](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51572698740) (push) | success in 3 min 14 s, still through `deploy.sh`, on the paused path. `infra-apply` skipped (no infrastructure change). Every object *unchanged* except the Deployment (the new image) |
| [e2e 51573235745](https://github.com/avivamidor1/intelligent-pr-review-assistant/actions/runs/51573235745) (`workflow_run`) | success in 9 min 3 s. HTTPS stable after 348 s; review after 16.5 s, same comment updated after 11.1 s; `restore` paused again |

State afterwards: `paused` (0 replicas, no Ingress, no forwarding rules), image `58e4b46d43c6`; the certificate is `ACTIVE` and expires 2027-01-28. **M15 is done.**
