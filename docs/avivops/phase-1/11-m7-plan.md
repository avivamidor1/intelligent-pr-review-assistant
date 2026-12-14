# 11 — M7 plan (Step B): Domain, Ingress & HTTPS

> Written 2026-12-14 · **Status: done 2026-12-14** (M7.0–M7.6; results and limitations under "Implementation notes"). Approved 2026-12-14, decisions 1–7 as proposed, with one adjustment on cost control: the budget stays at ₪70 (₪85 at most), and the load balancer doesn't run 24/7. **Pausing deletes the Ingress** (no forwarding-rule charges) and resuming re-applies it; the static IP and the `ManagedCertificate` are kept for fast restarts (decision 9, "Cost").
> Branch: `avivops/m7-ingress-https` (from `main` at `9828ac8`).

## Goal
`https://api.avivops.com/healthz` answers publicly with a valid Google-managed certificate. `http://` redirects to `https://`. The GitHub App delivers webhooks to `https://api.avivops.com/webhooks/github` instead of smee, and a real PR in `avivops-sandbox` gets its review comment from the cluster, with no port-forward and no smee.

Deliverables: a reserved global static IP and a DNS A record (yours); `deploy/k8s/` additions (BackendConfig, ManagedCertificate, FrontendConfig, Ingress, Service annotations, trusted-proxy setting); offline policy tests; the recorded verification; updated docs.

## Starting point (checked 2026-12-14, read-only)
- `main` = `origin/main` = `9828ac8`; working tree clean.
- **DNS is Cloud DNS in this project:** `dig NS avivops.com` → `ns-cloud-c{1..4}.googledomains.com`; public zone `avivops-com` (`avivops.com.`) exists in `aviv-517610`. This answers open item D2. No `api.avivops.com` record yet. **No CAA records**, so `pki.goog` and `letsencrypt.org` are both allowed by default (D5 needs nothing).
- No static IPs, forwarding rules or SSL certificates exist in the project yet.
- The workload is **paused** (`deployment/avivops 0/0`).
- Local kubectl is still 1.34 against a 1.36 server (M6 carry-forward).
- I couldn't read your budget: the Cloud Billing Budget API isn't enabled, and I didn't enable it. The last recorded value is ₪70/month (M6.3).
- Uvicorn 0.56.0, FastAPI 0.168.0.

## What I checked in Google's docs today (and what they changed)
- **GKE Ingress is in maintenance mode.** Google's Ingress concepts page says it gets bug fixes only and recommends the Gateway API. Ingress + `ManagedCertificate` is still supported and is what D8 and the roadmap chose. See decision 1.
- **The LB health check won't come from the readiness probe here.** GKE derives it from the readiness probe only if the pods exist when the Ingress is created, and it never picks up later probe changes. Our workload is often scaled to 0. So the health check must be set explicitly in a `BackendConfig` (`/healthz`, port 8080); otherwise GKE probes `/`, which returns 404, and every backend is unhealthy.
- **HTTP→HTTPS redirect** (`FrontendConfig.redirectToHttps`) needs HTTP left on. GKE then adds a redirect-only HTTP forwarding rule on the same IP. `kubernetes.io/ingress.allow-http: "false"` can't be used with a managed certificate anyway, at least until the LB is fully programmed.
- **Ingress class:** the managed-certs page requires the annotation `kubernetes.io/ingress.class: "gce"` and says `spec.ingressClassName` isn't supported.
- **Certificate:** up to 60 minutes after DNS and the LB are in place, plus up to ~30 minutes before the LB serves it. The A record must point **only** at the LB IP, with no AAAA record. The forwarding rule must be on 443 (GKE does that). Failure states: `FailedNotVisible` (DNS doesn't resolve to the LB IP yet), `FailedCaaChecking`/`FailedCaaForbidden`.
- **Load balancer → pod traffic** comes from Google Front Ends in `35.191.0.0/16` and `130.211.0.0/22`; health-check probes come from `35.191.0.0/16`. The LB sets `X-Forwarded-Proto` and appends `<client-ip>,<lb-ip>` to any `X-Forwarded-For` the client sent. Google warns that entries before those two are unverified.
- **Container-native load balancing (NEGs)** is the default on VPC-native clusters from 1.17. The docs don't say whether that includes Autopilot, so the Service gets the annotation `cloud.google.com/neg: '{"ingress": true}'` explicitly. GKE creates the health-check firewall rules itself.

## Who does what
Same as M6. **You** run every command that creates, changes or deletes a cloud resource (`gcloud … create`, DNS record changes, `kubectl apply/scale`, GitHub App settings), in your own terminal. I give you the exact commands, what each does and what it costs. **I** write the manifests, tests and docs, and run only free, read-only checks (`describe/list`, `dig`, `curl`, `kubectl get/describe/logs`, `kubectl apply --dry-run=server`, `gcloud logging read`). I never run a billable command without your explicit OK for that command.

## Subtasks (in order)

| # | Who | Subtask | Files / output | Depends on |
|---|---|---|---|---|
| **M7.0** | me | Commit this plan. | `11-m7-plan.md` | your approval |
| **M7.1** | you | **Budget + static IP (C8).** (a) Keep the budget at ₪70, or raise it to **₪85 at most** (recommended this month because of the ₪39 domain; see "Cost"), and tell me the value. (b) Optional but recommended: install a current kubectl (`gcloud components install kubectl` or `brew install kubectl`) so the skew warning goes away. (c) `gcloud compute addresses create avivops-ip --global --ip-version IPV4`. I check it with `gcloud compute addresses describe avivops-ip --global` and record the address (not secret). | notes here | — |
| **M7.2** | you | **DNS A record (D4).** `gcloud dns record-sets create api.avivops.com. --zone=avivops-com --type=A --ttl=300 --rrdatas=<IP from M7.1>`. No AAAA record. I check with `gcloud dns record-sets list --zone avivops-com` and `dig A api.avivops.com @ns-cloud-c1.googledomains.com` and a public resolver. | notes here | M7.1 |
| **M7.3** | me | **Manifests, tests and a local drain check** (details below). `kubectl apply --dry-run=server` (free). A local experiment shows what `/healthz` does during the drain (decision 4). | `deploy/k8s/*`, `tests/avivops/test_k8s_manifests.py`, `deploy/k8s/README.md` | M7.1 (the IP goes into `FORWARDED_ALLOW_IPS`) |
| **M7.4** | you apply, I verify | **Ingress up, certificate Active.** You scale to 1 and run `kubectl apply -f deploy/k8s/` (this creates the load balancer and starts its billing). I watch the Ingress, NEG health, `ManagedCertificate` status, and then verify: `curl -v https://api.avivops.com/healthz` (valid chain, 200), `curl -I http://…` (redirect), unsigned `POST /webhooks/github` → 401, `GET /docs` → 404; logs show the real client IP and no `/healthz` probe lines. Then **one pause/resume cycle** with the decision-9 commands: I check that the IP stays reserved, the `ManagedCertificate` and its Google certificate survive the Ingress deletion, and I time how long the re-created LB takes to serve HTTPS again. | results here | M7.2, M7.3 |
| **M7.5** | you, I verify | **Move the webhook (G10, roadmap M7.4).** In the App settings, set the webhook URL to `https://api.avivops.com/webhooks/github` (secret unchanged), stop smee-client, redeliver a recent delivery from *Advanced → Recent Deliveries*, then open a tiny PR in `avivops-sandbox`. I verify the delivery status (202), the pod's logs and the comment. **Paid: one review, about $0.01.** Then you close the PR, and pause the workload if you like. | results here | M7.4 |
| **M7.6** | me | **Docs + PR.** Phase README status (and D2 answered), roadmap M7 ✅ as built, checklist C8, D2, D4, D5, G4b, G10, architecture D8 (as built, plus the maintenance-mode note), §5 file list, §7 (internet → LB row) and §8 (SIGTERM row), `deploy/k8s/README.md` (costs, "Pause and resume" rewritten per decision 9, with the measured resume time), limitations carried forward. PR-readiness check, push, one PR. | docs | M7.5 |

After each **code** subtask: `uv run pytest`, `uv run ruff check src/avivops tests/avivops`, one commit, a short report, then I wait for your "continue". **External** subtasks get one commit each that records their non-secret results in this file.

## The manifests (M7.3)

| File | Content |
|---|---|
| `35-backendconfig.yaml` | `cloud.google.com/v1` `BackendConfig` `avivops`: `healthCheck` `type: HTTP`, `requestPath: /healthz`, `port: 8080` (the containerPort, as the docs require with NEGs), `checkIntervalSec: 10`, `timeoutSec: 5`, `healthyThreshold: 1`, `unhealthyThreshold: 3`. `timeoutSec` (backend) stays at the 30 s default: the webhook answers in milliseconds. No connection draining: one replica, so there's no other backend to drain to |
| `40-service.yaml` (changed) | Still `ClusterIP` 80 → 8080 (recommended with NEGs). Adds `cloud.google.com/neg: '{"ingress": true}'` and `cloud.google.com/backend-config: '{"default": "avivops"}'` |
| `50-managedcertificate.yaml` | `networking.gke.io/v1` `ManagedCertificate` `avivops`, `domains: [api.avivops.com]` |
| `51-frontendconfig.yaml` | `networking.gke.io/v1beta1` `FrontendConfig` `avivops`: `redirectToHttps.enabled: true`, `responseCodeName: PERMANENT_REDIRECT` (308; keeps the method if a client POSTs to `http://`, unlike 301) |
| `60-ingress.yaml` | `networking.k8s.io/v1` `Ingress` `avivops`. Annotations: `kubernetes.io/ingress.class: "gce"`, `kubernetes.io/ingress.global-static-ip-name: avivops-ip`, `networking.gke.io/managed-certificates: avivops`, `networking.gke.io/v1beta1.FrontendConfig: avivops`. One rule for host `api.avivops.com` → Service `avivops` port 80. Requests for any other host get the GKE default backend's 404, so the bare IP doesn't reach the app |
| `30-deployment.yaml` (changed) | Adds `FORWARDED_ALLOW_IPS` (decision 3). Probes unchanged |

`test_k8s_manifests.py` additions (offline): the Ingress uses the `gce` class annotation (not `ingressClassName`), names `avivops-ip`, the `avivops` certificate and FrontendConfig, has exactly one host `api.avivops.com` and routes it to Service `avivops` on a port the Service exposes. The certificate's only domain is that host. The redirect is enabled. No `allow-http: "false"`. The BackendConfig health check is `HTTP` on the container's port with the readiness probe's path. The Service is `ClusterIP` with both annotations, and the BackendConfig name matches. `FORWARDED_ALLOW_IPS` has no `*`, contains the two GFE ranges and the reserved IP, and nothing else. Every new object is in `avivops`. The existing "no secrets" checks already cover the new files.

## Decisions to approve

1. **Stay on GKE Ingress + `ManagedCertificate` (D8), despite maintenance mode.** It's supported, it's the documented path for Google-managed certificates on GKE Ingress, and it's the fewest objects. *Alternative:* Gateway API (`gke-l7-global-external-managed`) with a Certificate Manager certificate: Google's recommended direction, but another product (Certificate Manager) with its own DNS authorization and IAM, and more objects. Moving later only touches the edge (Ingress → Gateway + HTTPRoute); the Service and pod stay. I'll record it in the Phase 2 backlog.
2. **The health check is explicit in a BackendConfig** (`/healthz` on 8080), because the workload is often at 0 replicas when the Ingress is created or recreated. Not via the readiness probe.
3. **Trusted proxy headers: trust exactly the Google Front End ranges and our own LB IP.** `FORWARDED_ALLOW_IPS="35.191.0.0/16,130.211.0.0/22,<avivops-ip>"`, a Uvicorn setting read from the environment, so **no code change**. With it, Uvicorn takes the rightmost untrusted `X-Forwarded-For` entry: the real client, even if the client sent its own forged header. *Rejected:* `*` (Uvicorn then takes the **leftmost** entry, which any client can forge); turning proxy headers off (every log line would show a GFE address). The client IP is used for logging only. No security decision depends on it: webhook authentication is the HMAC signature. If Google adds GFE ranges, the only effect is that the log shows a GFE address.
4. **Readiness during the drain: no app change, if the local check confirms it.** Uvicorn 0.56's shutdown closes the listening socket **before** it runs our lifespan shutdown (the 90 s queue drain), I read this in its `Server.shutdown`. So during the drain `/healthz` isn't "200", it's connection refused, and both the kubelet probe and the LB health check fail, which is what §8 asks for ("stop accepting, readiness fails"). Kubernetes also takes a terminating pod out of the Service endpoints and NEG. The M6 carry-forward assumed the opposite. In M7.3 I'll confirm it with a free local experiment (an app whose shutdown takes a few seconds, polled during the drain) and correct §8 and the M6 note. Only if the experiment contradicts this will I propose a small change (a draining flag that makes `/healthz` return 503), and only with your OK. With one replica and `Recreate`, deliveries during a deploy or restart get a 502 from the LB either way. GitHub doesn't retry automatically, so you redeliver them or push again. That's already a known Phase 1 limitation (D3).
5. **Redirect HTTP to HTTPS** (the roadmap's acceptance criterion) instead of disabling HTTP. Up to 5 forwarding rules cost the same flat $0.025/h, so the extra HTTP rule is free.
6. **Host rule for `api.avivops.com` only.** Requests by bare IP or any other host name hit GKE's default 404 backend.
7. **Not now:** an SSL policy with TLS 1.2 minimum (GitHub uses modern TLS anyway; moved to M10 hardening), Cloud Armor, the App's optional Setup URL (G4f: no such route exists), IPv6.
8. **Who runs what**, as above.
9. **Pause and resume include the load balancer** *(your adjustment, approved 2026-12-14)*. The Ingress is the only object whose deletion removes the forwarding rules. Everything else stays in place, so a resume needs no DNS change and no new certificate:

   | Kept while paused | Why |
   |---|---|
   | Static IP `avivops-ip` | The A record keeps pointing at it. GKE doesn't release a reserved IP named by the annotation (checked in M7.4). **Costs $0.01/h ≈ $7.3/month while unattached** |
   | `ManagedCertificate` `avivops` (and its Google certificate) | No re-validation on resume, if GKE keeps the certificate while no Ingress uses it (checked in M7.4) |
   | BackendConfig, FrontendConfig, Service, Deployment (at 0), secrets, cluster | Free, or covered by the free tier |

   - **Pause** (Ingress first, so traffic stops before the pod drains):
     `kubectl -n avivops delete -f deploy/k8s/60-ingress.yaml` then `kubectl -n avivops scale deploy/avivops --replicas=0`
   - **Resume:** `kubectl apply -f deploy/k8s/` (recreates the Ingress and sets `replicas: 1`), then `kubectl -n avivops rollout status deploy/avivops --timeout=5m`, then wait until `curl https://api.avivops.com/healthz` returns 200. GKE usually needs several minutes to program a new load balancer; M7.4 measures it.
   - **Status:** `kubectl -n avivops get deploy,ingress` and `gcloud compute forwarding-rules list` (empty while paused).
   - The `deploy/k8s/README.md` "Pause and resume" section from M6 is rewritten to these commands in M7.6. The old pod-only pause is kept as a "short break" option, with a note that it leaves the LB billing.
   - Deliveries sent while paused fail (no load balancer). Redeliver from *Recent Deliveries* or push again, as in M6.
   - The health check comes from the BackendConfig (decision 2), so recreating the Ingress while the pod is at 0 still gets the right health check.

## Acceptance criteria
- `curl -v https://api.avivops.com/healthz` → 200 with a valid certificate for `api.avivops.com` (issued by Google Trust Services or Let's Encrypt, no `-k`).
- `curl -I http://api.avivops.com/healthz` → 308 to `https://…`.
- Unsigned `POST https://api.avivops.com/webhooks/github` → 401; `GET /docs` → 404; a request to the bare IP → the default backend's 404.
- `ManagedCertificate` `Active`; all backends `HEALTHY` in the backend service.
- The access log shows the real client IP (your own public IP for your `curl`; GitHub's for deliveries), not a `35.191.*`/`130.211.*` address. Still no `/healthz` probe lines in Cloud Logging.
- GitHub's *Recent Deliveries* show 202 for the PR event; the review comment appears on the sandbox PR, posted by the App, from the GKE pod (no smee, no port-forward).
- One pause/resume cycle works: after the pause, `gcloud compute forwarding-rules list` is empty and `avivops-ip` is still reserved; after the resume, `https://api.avivops.com/healthz` answers 200 with the same certificate, without any DNS change. The time to resume is recorded.
- `uv run pytest` passes offline (690 + new tests); `ruff check src/avivops tests/avivops` is clean.

## Cost (prices read from Google's network pricing page today, us-central1/global, USD)

| Item | Price | Notes |
|---|---|---|
| Forwarding rules (LB) | **$0.025/h for up to 5 rules** ≈ **$18.3/month** | HTTPS + HTTP-redirect rules = 2 rules, same price. **Bills whenever the Ingress exists, even with the pod at 0** |
| Static IP `avivops-ip` | **free** while attached to a forwarding rule; **$0.01/h (≈ $7.3/month) while reserved but unattached** | Unattached between M7.1 and M7.4 (hours: cents), and whenever the Ingress is deleted but the IP kept |
| LB data processing | $0.008/GiB in and out | Webhooks are KBs: cents at most |
| Google-managed certificate | no charge (RSA-2048/ECDSA keys) | |
| Cloud DNS | zone already exists; one more record | Zone and query prices **not verified today** (the page didn't load); expected to be cents |
| Pod (unchanged from M6) | ≈ $0.016/h while running | |
| Anthropic | ≈ $0.01 for the M7.5 review | |

**With the pause/resume workflow (decision 9), the LB doesn't run 24/7.** The IP is free while the LB uses it and $0.01/h while paused, so the fixed part is about **$7.3/month whatever you do**. Each hour of testing adds about $0.025 (LB) + $0.016 (pod) ≈ **$0.04**.

| Usage per month | IP | LB | Pod | Total |
|---|---|---|---|---|
| Paused all month | $7.3 | 0 | 0 | **≈ $7.3** |
| 40 h of testing | ≈ $6.9 | $1.0 | $0.6 | **≈ $8.5** |
| 24/7 (for comparison) | 0 | $18.3 | $11.7 | ≈ $30 |

That's roughly ₪25–30/month at an assumed ~₪3.6/$ (exchange rate not checked). **December:** about 17 days remain, so the IP costs ≈ $4 (≈ ₪15). On top of the ₪39 domain and M6's pod hours, that lands around ₪60–65 against a ₪70 budget: tight, which is why I suggest ₪85 for this month. From January, without the one-time domain cost, ₪70 leaves plenty of room. Budgets only alert; they don't stop spending, so the pause habit is what actually controls cost.

**Other ways to stop paying** (also in `deploy/k8s/README.md`, M7.6):
- *Full stop:* pause, then `gcloud compute addresses delete avivops-ip --global` and delete the A record. That saves the $7.3/month, but coming back means a new IP, a new A record and a new certificate (up to ~60–90 min). Worth it only for a long break.
- Scaling the pod to 0 **without** deleting the Ingress does **not** stop the LB charges.

## How we'll verify
- **Offline (free):** pytest (manifest policy), ruff, `kubectl apply --dry-run=server`, the local drain experiment.
- **Cloud (free, read-only):** `gcloud compute addresses describe`, `gcloud dns record-sets list`, `dig`, `kubectl describe ingress/managedcertificate`, `gcloud compute backend-services get-health`, `curl -v`/`openssl s_client` for the chain, `kubectl logs`, `gcloud logging read`.
- **Paid:** one sandbox review (~$0.01), in M7.5.

## Risks
- **Certificate stuck in `Provisioning`/`FailedNotVisible`:** usually DNS not yet propagated or a wrong record. Checked in M7.2 before the apply; the cert can take up to ~90 minutes in total. No CAA records exist, so CAA isn't a risk.
- **Backends unhealthy:** if the BackendConfig isn't attached (annotation typo, Service port not referenced by the Ingress), GKE probes `/` → 404. The tests check the wiring; `get-health` shows it live.
- **NEG annotation:** once applied, Google says not to remove or change it.
- **Autopilot/NEG unknowns:** the docs don't state NEG defaults for Autopilot; the explicit annotation covers it. The dry run and `kubectl describe` will show any rejection.
- **The certificate while the LB is paused:** not verified that GKE keeps a `ManagedCertificate`'s Google certificate when no Ingress uses it (M7.4 checks it). Google renews a managed certificate before it expires (45 or 90 days) only while the domain resolves to a load balancer serving it, so renewal needs the LB up at some point in the renewal window. If a resume ever finds the certificate expired or failed, the fix is to wait for re-provisioning (up to ~60–90 min) or delete and re-apply `50-managedcertificate.yaml`. M10 can add a reminder based on the expiry date.
- **Webhook gap during the switch (M7.5):** between changing the URL and the pod being Ready, deliveries fail. Redeliver from GitHub.
- **smee channel:** after M7.5 nothing reads it, but it stays valid. Keep it for local development (it's "semi-secret").

## Out of scope
CI/CD, Workload Identity Federation, digest pinning (M8); E2E in CI (M9); alerts, uptime check, SSL policy, resource tuning (M10); Gateway API (Phase 2 backlog); multiple replicas (D3).

---

## Implementation notes

### M7.1: budget, kubectl and static IP (2026-12-14, you)
- **Budget:** kept at **₪70/month** (your choice; ₪85 was the suggested maximum for December). December is expected around ₪60–65, so the 90%/100% alerts may fire this month.
- **kubectl:** you verified v1.36.7 (from the Google Cloud SDK) in your terminal. The shell I run in resolves `/opt/homebrew/bin/kubectl` v1.37.4. Both are within ±1 of the 1.36.6 server, so the M6 skew issue is resolved. The old 1.34 at `/usr/local/bin` (Docker Desktop's) is still on `PATH`, behind both.
- **Static IP (C8):** `avivops-ip` = **`34.117.122.90`** (not secret): global, `EXTERNAL`, IPv4, Premium tier, created 2026-12-14 15:49 UTC. Status `RESERVED` with no users, so it bills $0.01/h until the Ingress attaches it in M7.4.

### M7.2: DNS A record (2026-12-14, you)
- `api.avivops.com.` `A` `34.117.122.90`, TTL 300, in the Cloud DNS zone `avivops-com`. Only the NS and SOA records existed before.
- Checked: Google's authoritative server (`ns-cloud-c1`), `8.8.8.8` and `1.1.1.1` all return `34.117.122.90`. No AAAA record. No CAA records on `api.avivops.com` or `avivops.com`, so Google's CAs are allowed by default. DNS is ready for the certificate (no `FailedNotVisible` expected from DNS).

### M7.3: manifests, tests and the drain check (2026-12-14)
- **New:** `35-backendconfig.yaml`, `50-managedcertificate.yaml`, `51-frontendconfig.yaml`, `60-ingress.yaml`, as planned. **Changed:** `40-service.yaml` (NEG and BackendConfig annotations) and `30-deployment.yaml` (`FORWARDED_ALLOW_IPS="35.191.0.0/16,130.211.0.0/22,34.117.122.90"`). The `deploy/k8s/README.md` update is part of M7.6.
- **NEG annotation:** `kubectl diff` showed that GKE had **already** added `cloud.google.com/neg: '{"ingress":true}'` to the Service. So NEGs are the default on this Autopilot cluster, which answers the open question from the docs. The manifest now carries that exact string, because Google says not to change it once applied. The only Service change applied in M7.4 is the added `backend-config` annotation.
- **Server-side dry run** (`kubectl apply --dry-run=server -f deploy/k8s/`): every object accepted. The BackendConfig, ManagedCertificate, FrontendConfig and Ingress would be created; the Deployment change is `FORWARDED_ALLOW_IPS` plus `replicas: 0 → 1` (the workload is paused). One expected warning: `kubernetes.io/ingress.class` is deprecated in favour of `spec.ingressClassName`. GKE's managed-certificate docs still require the annotation (decision 1, maintenance mode).
- **Tests:** 7 new policy tests in `tests/avivops/test_k8s_manifests.py` (Service NEG and BackendConfig wiring, health check = readiness path on the container port, Ingress class/IP/certificate/FrontendConfig annotations, no `allow-http`, single-host routing to a referenced Service port, certificate domain, 308 redirect, trusted proxies = GFE ranges + LB IP, no `*`). The apply-order test now lists the 9 files. 697 offline tests pass; ruff is clean.
- **Drain check (decision 4), local and free:** a stand-in FastAPI app whose lifespan shutdown blocks for 6 s, run under Uvicorn 0.56.0 and polled once a second after SIGTERM. Uvicorn logged `Shutting down`, closed the listening socket, and only then started the lifespan shutdown (0.2 s after the signal). From t+1 s until the process exited, every `/healthz` was **connection refused**. So during our 90 s queue drain the kubelet probe and the LB health check both fail, as §8 asks. **No app change.** The M6 carry-forward ("`/healthz` keeps returning 200 while draining") was wrong and is corrected in M7.6. The process again exited with `-15` (Uvicorn re-raises SIGTERM, as noted in M6.2).

### M7.4: Ingress up, certificate Active, pause/resume cycle (2026-12-14)
You applied `deploy/k8s/` (pod scaled 0 → 1 by the manifest) at about 16:08 UTC. My checks were read-only.

| Check | Result |
|---|---|
| Load balancer | Two forwarding rules on `34.117.122.90`: `k8s2-fr-…` (80, redirect) and `k8s2-fs-…` (443). Both existed by 16:11; the HTTP redirect answered at 16:13; HTTPS 200 at 16:18, **about 11 minutes after the apply**. The static IP's status went `RESERVED` → `IN_USE` |
| Backend health | `HEALTHY` (pod `10.47.128.20:8080`, a NEG endpoint). The health check GKE created is HTTP `/healthz` on 8080 every 10 s, from our BackendConfig (decision 2) |
| Certificate | Google certificate `mcrt-6c9eccf6-f518-4b10-8e07-eb7230289829` `ACTIVE`, domain `api.avivops.com` `ACTIVE`, issued by Google Trust Services `WR3` (chain → GTS Root R1 → GlobalSign Root CA). `curl` and `openssl s_client` verify it without `-k` (`Verify return code: 0`), TLS 1.3, HTTP/2. Valid 2026-12-14 → **2027-01-28 (a 45-day certificate)**. The `ManagedCertificate` object kept showing `Provisioning` for a while after Google's side was `ACTIVE` and HTTPS already worked; it caught up to `Active` within ~30 min |
| HTTP | `GET`/`POST http://api.avivops.com/…` → **308** to `https://api.avivops.com:443/…`. A body-less `POST` over HTTP gets **411** from the Google front end before the redirect (`Content-Length` required); GitHub always sends a body and uses HTTPS anyway |
| App routes | `GET /healthz` → 200 `{"status":"ok"}`; unsigned `POST /webhooks/github` → **401** `missing_signature`; `GET /docs` → 404 |
| Bare IP / other hosts | Served by GKE's default backend (`kube-system/default-http-backend`): `/healthz` → `alive`, everything else → 404 "backend NotFound". Our app never sees them (decision 6) |
| Client IP (decision 3) | The access lines show the caller's real public IP for my `curl`s, not a `35.191.*`/`130.211.*` address. The port shows as `0`, since `X-Forwarded-For` carries none |
| Cloud Logging | Every entry since the start is `jsonPayload` with correct severity; **0** `textPayload` entries; **no `/healthz` lines** (the M6.2 filter drops LB probes and external `/healthz` requests alike) |
| Scanners | Within minutes of the certificate being issued, two unknown IPs sent `GET /` → 404 from the app (certificate-transparency logs make new hostnames public). Expected; nothing is exposed but the two endpoints |

**Pause/resume cycle (decision 9):**
- **Pause** (you, about 16:44): `kubectl -n avivops delete -f deploy/k8s/60-ingress.yaml`, then scale to 0. At 16:45 I checked: no forwarding rules, target proxies, URL maps, backend services or NEGs left; `avivops-ip` back to `RESERVED` (so $0.01/h); the Google certificate `mcrt-6c9eccf6…` still present and `ACTIVE`; the `ManagedCertificate`, BackendConfig and FrontendConfig kept; DNS unchanged; HTTPS not answering.
- **Resume** (you, apply at **16:47:55**): pod Ready at 16:48:35 (40 s); forwarding rules back by 16:50:44; **HTTPS 200 at 16:53:30, about 5½ minutes after the apply**. GKE recreated the same forwarding-rule names, attached the **same certificate** (`mcrt-6c9eccf6…`, same expiry), and the backend was `HEALTHY` again. The HTTP redirect works. No DNS change and no re-validation were needed.
- So the plan's two open points are settled: GKE keeps a reserved IP named by the annotation, and it keeps the managed certificate while no Ingress uses it.
- **Still open:** renewal. The certificate expires 2027-01-28, so Google will try to renew it from about 2026-12-29. The load balancer has to be up for some time in that window, or the certificate may lapse; the fix then is re-provisioning on the next resume (up to ~60–90 min). Recorded as a limitation for M7.6.

### M7.5: webhook moved to the cluster, live review (2026-12-14)
- **You:** set the App's webhook URL to `https://api.avivops.com/webhooks/github` (secret unchanged), stopped `smee-client`, redelivered a `pull_request.closed` delivery (GitHub: **200** in 0.21 s), and opened [avivamidor1/avivops-sandbox#5](https://github.com/avivamidor1/avivops-sandbox/pull/5) ("docs: M7.5 GKE webhook smoke test", one change to `README.md`).
- **Redelivery** (16:59:09 UTC): the pod logged `webhook ignored` (`pull_request`/`closed`, reason `unsupported_action`, status 200). So the HMAC signature check passes through the load balancer with the secret from Secret Manager.
- **PR #5** (opened 17:02:21): `webhook queued` with status **202** at 17:02:24.8 (job `2f4b12a7…`, head `b787f315`), `installation token created` 0.35 s later, `review job finished` at 17:02:32.9 with outcome **`full`**, `risk_level: low`, `duration_ms: 8053`, comment `7707105079`. From the PR opening to the comment: **about 11 s**.
- **Comment:** posted at 17:02:32 by `avivops-review-bot[bot]` (`performed_via_github_app` = `avivops-review-bot`): Risk 🟢 Low, complexity 1/10, 1,938 characters, marker `avivops:review v1 sha=b787f31…`.
- **Client IPs:** the two deliveries' access lines show `9.234.106.57` and `9.234.98.191`. Both are inside GitHub's published webhook ranges (`gh api meta` → `hooks`: `9.234.106.48/28`, `9.234.98.176/28`). That confirms decision 3 against real GitHub traffic.
- **Logs:** a scan of the pod's last hour for token prefixes (`ghs_`, `sk-ant`), private-key headers and the PR's title found **0** matches. Pod `1/1`, 0 restarts.
- No smee and no port-forward were involved. Estimated cost: about $0.01. You close PR #5 (unmerged) and pause when convenient.

### M7.6: docs and limitations carried forward (2026-12-14)
Docs updated: the phase README (status, D2/Q2 answered, this file listed), roadmap M7 ✅ as built, checklist C8, D2, D4, D5, G4b and G10 done, architecture D8 (as built, cost control, the maintenance-mode note), §5 (the M7 files), §7 (internet → LB) and §8 (SIGTERM, as verified), the corrected M6 drain note, and `deploy/k8s/README.md` (the new files, "Public endpoint" checks, and "Pause and resume" rewritten per decision 9 with the measured times). All acceptance criteria above are met. No code or dependency changes in M7. Deviations from the plan text: the NEG annotation is pinned to GKE's own string (M7.3), and the pause/resume cycle ran before the webhook move. 697 offline tests pass; `ruff check src/avivops tests/avivops` is clean. The workload was left **paused** (Ingress deleted, pod at 0, IP reserved).

Carried into M8 and later:
- **Certificate renewal while paused:** Google-managed certificates here last 45 days (the current one expires **2027-01-28**). Renewal starts about 30 days before expiry (from about **2026-12-29**) and needs the load balancer serving the certificate. Resume for a while in that window, then check `gcloud compute ssl-certificates list` shows a later expiry. If a resume finds it expired or failed, wait for re-provisioning (up to ~60–90 min) or delete and re-apply `50-managedcertificate.yaml`. M10: an expiry reminder.
- **Deliveries while paused or restarting fail** (no LB, or a 502 during the drain with one replica). GitHub doesn't retry them; redeliver from *Recent Deliveries* or push again. M9's E2E must resume first and wait for HTTPS 200 (~5½ min from a pause, ~11 min the first time).
- **Idle cost:** about $7.3/month for the reserved IP even when everything is paused; each hour of testing adds about $0.04. Deleting the IP saves that, but a return then needs a new A record and certificate.
- **M8's deploy job** must not leave the LB running by accident: `kubectl apply -f deploy/k8s/` recreates the Ingress and sets `replicas: 1`. Decide in M8 whether deploys apply `60-ingress.yaml` or leave the paused state alone.
- **GKE Ingress is in maintenance mode** (Google recommends the Gateway API). Phase 2 backlog: Gateway + Certificate Manager; only the edge objects change.
- **TLS policy:** Google's default SSL policy (TLS 1.0+ allowed). A TLS 1.2-minimum SSL policy is in M10's hardening list.
- **`FORWARDED_ALLOW_IPS` holds the LB IP.** If `avivops-ip` is ever replaced, update `30-deployment.yaml` (the policy test pins it). If Google adds Front End ranges, logs show a GFE address instead of the client; nothing else is affected.
- **Scanners** found the hostname within minutes of the certificate (CT logs). They get 404s from the app; M10's alerts should ignore 404 noise.
- Still open from M6: the image tag is set by hand (M8), the allowlist has one account (add your partner's), resource tuning (M10), library warnings on stderr (M10).
