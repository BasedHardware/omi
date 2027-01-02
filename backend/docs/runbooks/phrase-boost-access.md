# Phrase boost access and rollback design review

**Live NO-GO.** SCA-10943, draft #30235 at `38ba033799`, design and synthetic
tests only. [The procedure](phrase-boost-canary.md) and runner #1350 remain
unarmed. SCA-10946 has three historical checks out of four and no primary
parse. A dedicated GKE namespace is a proposal. No access decision follows
from these tests, elapsed time or a passing CI run.

## What prevents a private read

* **Repository evidence.** `scripts/phrase_boost_canary.py` leaves
  `private_read = None` and exits before execution. In
  `scripts/phrase_boost_reader.py`, the adapter supplies both identity strings,
  inventory and grant. Validation compares these inputs. There is no listener,
  authenticated adapter or issuing authority. In `charts/`, the internal
  gateway's `templates/gateway.yaml` listens on HTTP and the worker chart's
  `templates/live-embedding.yaml` routes 8080 to embedding. Neither establishes
  a channel to a specific reader.
* **Prior Release findings**, SCA-10943 thread `01a2aa47`, unverified here.
  Control lacks a private pod route and its shared administrators control the
  user units. NetworkPolicy enforcement, private CA and mesh credentials
  were unavailable. Moving inside the VPC solves neither peer authentication
  nor shared administrative control. A projected token with a dedicated
  audience can supply [pod identity via TokenReview](https://kubernetes.io/docs/reference/access-authn-authz/service-accounts-admin/#verifying-and-inspecting-private-claims).
  A bearer token alone cannot authenticate the receiving endpoint before
  disclosure or identify a particular container inside that pod.
* **Missing capability.** Release must identify a supported private encrypted
  transport with independently trusted peer identities and protected key
  custody. Before **either** side sends a bearer token or grant, both must
  authenticate the channel peer and bind it to the intended deployment,
  pinned code and current pod. Bind caller to its approved unit, service
  account UID, phase and run, and server to the selected reader pod UID and
  worker incarnation. Reject mismatches, stale identity and redirects before
  disclosure. Include authority connections and exclude proxies that can
  terminate or log credentials. No verified provider or bootstrap for this
  exists in the evidence. Do not exchange tokens to bootstrap trust, build a
  CA, or fall back to pod proxy, an arbitrary worker endpoint or cached data.

## Controller operations and permission boundaries

These are requirements derived from source, **not effective grants**.
Paths below are relative to `backend/`. In `prod-omi-gke`, scope all worker
objects to `prod-omi-backend`. M is `prod-omi-batch-pipeline-worker`, B is
`prod-omi-batch-pipeline-worker-pb`. D means `apps/deployments`, H means
`autoscaling/horizontalpodautoscalers`, S means `apps/deployments/scale`
and P means `monitoring.googleapis.com/podmonitorings`. Use named resources
and verify UID on every action. All lifetimes end early on completion or
revocation. No caller may borrow another phase's identity.

| Actor and window | Calls in `scripts/phrase_boost_canary.py` or required new operation | Minimum authority and limits |
| --- | --- | --- |
| Qualification unit, separately cleared once, ≤60 s | `scrape` on one designated ready M, no trial epoch | One fixed read through the reader. No discovery, substitution or retry even on timeout. Historical CLI help needs no data. Independent flag and GMP checks require only the read operations below. |
| Release reserve, one locked change before arm | `execute('reserve')`, `exchange(True)` | Read inactive flag, list pods M/B, get D M/B, get and patch H M under resourceVersion for three metric aliases and 3–12 → 2–11. If still at K, get/update S M under current-replica precondition K → K−1. End at confirmed drain or abort. |
| Watch, START through earliest stop or START + 14400 s | `observe`, `snapshot`, `admission_time`, `server` | List pods M/B, get D M/B and H M, read flag and fixed GMP aggregates, read all ready controls off and one trial on. Rebaseline changed controls, stop on trial change. Only renew this run's heartbeat and signal stop. **Today `execute('watch')` calls `rollback()` in finally**, requiring all rollback powers. Route that exit to the shared claim before splitting identities. |
| Independent loss monitor and cutoff timer, armed before activation | Proposed heartbeat check and absolute timer | Monitor gets only this run's heartbeat. Timer reads immutable deadline. Each can submit its own stop event only. No worker, grant, claim-write or flag permissions. Keep supervised until verified recovery, then disarm both and retire heartbeat. |
| Rollback executor, one winning run, ≤5400 s | `rollback`, `park`, `exchange(False)` | Read flag and request inactive-only write with readback. Get/patch D B for worker flag false and replicas zero together, list B pods until none, get H M and check reservation. Get/update S B 0 → 1 exactly once, get/list/watch D B for rollout, attest and read fresh B off. Park again and verify zero. Only then get/patch H M under resourceVersion to restore original three metrics and 3–12. No primary scale, adapter write, admission or delete. |
| Cleanup unit, distinct approval after 7200 continuous seconds at verified 100%, ≤600 s | `execute('cleanup')` | Read full rule, list M/B pods, get D M/B and H M. Check every ready M boosted with no trial epoch, B drained and H restored. Delete only D B and P B, get/list/watch those names to wait for deletion. Reset FULL_SINCE on interruption. External proof required because the CLI checks elapsed time and current state alone. |

**API details.** Pod selection uses a label in a collection LIST, which
[RBAC cannot restrict to named pods](https://kubernetes.io/docs/reference/access-authn-authz/rbac/#referring-to-resources).
Confine that namespace-wide view to a trusted inventory service and return
only authorized facts. Use a constrained writer for patch bodies and
transitions. A named Deployment patch alone permits template changes beyond
parking. For the expected client calls see kubectl v1.36
[conditional scale](https://github.com/kubernetes/kubectl/blob/v0.36.0/pkg/scale/scale.go#L112-L130),
[rollout status](https://github.com/kubernetes/kubectl/blob/v0.36.0/pkg/cmd/rollout/rollout_status.go#L170-L180)
and [delete wait](https://github.com/kubernetes/kubectl/blob/v0.36.0/pkg/cmd/wait/delete.go#L73-L82).
Require exact `metadata.name` selectors on restricted lists and watches.
Release must verify the pinned client's discovery GETs, resource verbs,
preconditions and retries. The CLI shells out with a named kubecontext and
gcloud. A pod service account does not supply that configuration by itself.
Separate Release operations such as chart creation, initial B activation,
primary changes, adapter edits and opening the rule remain outside these roles.

**Flag and Monitoring boundaries**

* `scripts/omi_flags.py:664` and `cmd_set` both use
  `database/omi_flags.py:read_all`. They get `omi_flags_meta/state` and
  query **all** `omi_flags` documents. The candidate target in
  `deploy/runtime_env.yaml` is project `based-hardware`, database `omi-flags`.
  Release must verify both writer environment values. Keep
  `datastore.entities.get` and `datastore.entities.list` at the flag service.
  Expose only the decision fields for `batch_parakeet_phrase_boost`, including
  whether an allowlist exists. Keep documents, accounts and CLI output private.
* Only a guarded stop writer may execute `set --inactive` for that active key
  with the expected version. `write_rule` reads the flag and meta, sets both
  and appends `omi_flags_audit/{auto}` transactionally. Its unconditional sets
  require `datastore.entities.create` and `datastore.entities.update`, plus
  `datastore.databases.get` for transactions and the reads above
  ([Firestore method permissions](https://docs.cloud.google.com/firestore/native/docs/security/iam)).
  Limit optional Redis SET to `omi_flags:version`. Verify the durable rule
  directly. No delete, mirror, arbitrary set or shared writer credentials.
  Database IAM alone cannot enforce that single transition. This narrow
  interface is missing.
* `scripts/phrase_boost_gate.py:server` uses one global Prometheus instant
  query in `based-hardware` for backend-integration loaded, failed and read
  counts over the admission window. Verify [Monitoring read access](https://docs.cloud.google.com/monitoring/access-control)
  (`monitoring.timeSeries.list`) on that metrics scope. Mediate the fixed
  query so callers cannot query other series. Rollback needs no GMP.
  Release estimated ≤2 indirect `_ramp` document reads per two-pump scrape
  on cache misses at this revision. This excludes flag CLI reads. Recheck
  collectors, total sampling cost and the separate vocabulary budget before use.

## Proposed custody and revocation

Use separate non-interactive identities. No component below is provisioned.
The following are logical operations behind a trusted policy boundary. A
shared writable Lease or ConfigMap would let a caller replace the policy or
clear a claim. No phase gets raw ledger writes.

| Principal | Exclusive scope |
| --- | --- |
| Release approver | Before arm, seal a unique run ID, START, fleet, namespace, M/B UIDs, allowed template digests, phase principals, original/reserved HPA fingerprints, fallback deadline and permitted transitions. Preauthorize one replacement discovery after drain. No later widening by the executor. |
| Inventory verifier | For this run only, list pods by instance, get selected pods and their named `apps/replicasets` and D owners. Verify caller workload chain too, including its Job or ReplicaSet and parent in the control namespace. If separately approved, only a dedicated verifier may create cluster-scoped `authentication.k8s.io/tokenreviews` with exact audience checks. No `system:auth-delegator` or worker-wide reviewer grant. |
| Grant issuer | Read sealed scope, claim, current inventory and revocation generation. Create only bounded single-use grants for the active phase. For rollback require committed claim, inactive rule, verified old drain, reserved HPA and authorized restart. Discover exactly one new ready, flag-off B for this START and pin it through verification, even after watch ends. No operator rebinding. |
| Independent revoker | Advance only the phase or run denial generation, stop issuance and invalidate pending reads, close channels and verify denial of old and fresh requests. Watch revocation leaves preauthorized rollback intact. Revoke rollback reads independently of emergency containment. Full loss of write authority requires immediate escalation. |
| Authority ledger and stop coordinator | Only the authority performs atomic consume, pin, heartbeat comparison, one claim and per-step transitions on precreated run records. No deletion or reset by workloads. Retain consumed IDs, terminal claims and revocation tombstones through the entire replay window. Missing state or restored stale state blocks progress. A durable service, administrator and retention policy remain undecided. |
| Reader inside the selected pod | Only request current evidence and atomic consumption. No general cloud or cluster permissions. After validation, perform only `GET http://127.0.0.1:8080/metrics`. Reject caller destinations, alternate paths, queries, bodies, forwarding and redirects. Only allowlisted gate totals leave the pod after both pumps pass freshness and completeness checks. |
| Stop writer and alert relay | Writer alone applies the fixed rollback transitions above against the current claim. A separate relay can deliver a deduplicated, sanitized alarm to Release on SCA-9157. No tokens, raw pages, inventory or errors in alerts. Persist alarm intent even if delivery fails. |

If Kubernetes is the backing store, precreate separate named objects in the
isolated control namespace. For a heartbeat Lease (`coordination.k8s.io`),
watch needs get/update on its own Lease, loss monitor get only. Treat even
its timestamps as untrusted and measure renewal at the supervisor. For a
run ConfigMap, only the ledger service needs get/update on that name with
resourceVersion and UID checks. Keep sealed policy separately read-only.
No runtime create, delete or broad list. Only an approved custodian may
provision and retire those objects outside runtime, with independently
retained tombstones. Verify size bounds, contention, fault recovery and
protection against recreation before selecting this storage proposal.

Each read expires at the earlier of 60 seconds or phase end. Bind the grant
to the authenticated caller and reader, generation, phase, run, unique request,
deployment UID, pinned build, pod UID, worker container ID and restart count,
flag and epoch. Recheck live ownership, readiness, incarnation, expiry and
revocation on consumption **before I/O** and before releasing the response.
Deny on uncertainty. Require a round trip under five seconds and both pump
ages including elapsed time under 60 seconds. A timed-out claim stays spent.
The draft's SQLite consume and separate attestations lack a shared atomic
revocation decision or channel shutdown.

### Who can change or impersonate these principals

Release must return a private, effective access inventory mapping each row
below to actual people, groups, service principals, inherited grants, delegated
paths and bypass rights. Include both namespaces. The repo cannot identify
all live holders. Treat anyone able to change code, inputs or execution as
a custodian of that identity. Require Security acceptance of the named set.

| Boundary | Evidence and required verification |
| --- | --- |
| M/B, reader and other worker jobs | `charts/batch-pipeline-worker/` prod values, `templates/serviceaccount.yaml` and `templates/deployment.yaml` bind the worker KSA to a cloud account. Record-seal templates reuse the KSA and the sweeper template binds pod list. A sidecar shares the pod identity and network. Verify effective bindings, metadata access, projected volume isolation and control of all co-tenants. Reject service-account-only reader authentication. |
| Qualification, watch, both triggers, executor, cleanup, verifier, issuer, revoker, writer and relay | For **each** proposed identity check [both GKE IAM and RBAC](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/role-based-access-control), including inherited project `container.*` rights, role aggregation, bind/escalate/impersonate, service account token creation, secret access and rights to launch or alter workloads under that account. Include exec, attach, debug containers, node/cluster admins, privileged workloads, admission controllers and controllers that reconcile templates. Verify no shared operator or agent can control any of these. |
| Cloud identities, flags, evidence and ledger | Enumerate IAM policy editors, group admins, Workload Identity mappings and provider editors, service-account actAs, token creation and key management, flag/Redis writers, storage and backup/restore admins. Include ledger object create/update/patch/delete, namespace deletion, storage mounts and recovery from snapshots. Separate policy approver, issuer, revoker and executor administration. An authority able to reset history defeats the claim. |
| Source, images and deploy workflow | `.github/workflows/gcp_diarizer.yml` uses dispatch, the prod environment and federated `omi-ci-deployer-prod` for worker changes. `.github/CODEOWNERS` lists the owner for workflows and the worker chart. Neither establishes enforcement for controller scripts or a proposed control environment. Verify repo/org admins, ruleset bypass, reviewers and self-approval, dispatch/ref restrictions, Actions and runner admins, reusable actions, registry writers, digest provenance, federation conditions, other workflows sharing the deployer and out-of-band Helm writers. Require protected reviewed digests and a separate approved deployment path. |

On recovery, verify inactive rule, final drain and exact restored HPA before
retiring the backstop. Close grants and sessions, remove temporary bindings,
workloads, projected access, routes and listeners, and check replay and new
requests fail. Preserve private audit and claim records. Cleanup needs a new
approval and narrowly reopened access, then the same teardown. Reserved
identities, keys or grants need explicit David approval. Pipeline and Security
must review the channel, custody, enforcement, expiry and recovery evidence
before any access request. Release must separately clear qualification,
re-pin and revalidate every phase before arming.

## One rollback per run

1. Before activation persist one armed record per sealed run. Heartbeat
   loss and the independent START + 14400 timer submit events even if watch
   credentials are gone. Validate against trusted time and heartbeat state.
   Send watch completion, SIGTERM and manual stops through the same path.
   One atomic transition from armed to claimed records the winner, fencing
   generation and fixed end at `min(claim time, START + 14400) + 5400`.
   Losers and replays can inspect status only. No expiring lock takeover,
   second rollback or deadline extension on restart.
2. The executor resumes the same claim. Journal intent **before** each
   external effect, fence stale writers at dispatch and require operation ID,
   object identity and version preconditions. Read back the result before
   advancing. Deactivate if active and park even if the flag store fails.
   Verify zero replicas and no terminating pods. With a confirmed reservation
   and inactive rule, restart once. Verify positive fresh unboosted windows
   and GPU work on the pinned replacement. Park and drain it before the
   conditional HPA restore. Confirm the original spec before closing.
3. Treat an unacknowledged write as pending, including after process death.
   Reconcile flag/version/audit, B spec, pods and HPA against the recorded
   step. Never resend the ambiguous mutation. Fence any late commit before
   trusting an absent result. If the restart may have landed, only compensate
   to false/zero under verified authority and recheck drain. Keep the slot
   reserved, block restoration and alert on any missing proof, second
   incarnation, revocation or expiry. If containment cannot be verified,
   report **unknown**, keep the alarm active and require Release recovery.
   An ambiguous HPA write needs readback and escalation, never a second patch.

### Limits of the offline evidence

`tests/unit/test_phrase_boost_reader.py` uses a test-only SQLite row keyed by
START in a per-run file. Independent connections race loss against cutoff,
also with watch exit. Reopening the file before execution and after completion
preserves one winner. The real rollback and reader run against fake rule,
cluster, clock, issuer and pump data. The tests cover wrong epoch, early
signals, caller restrictions, revocation before restart, between samples and
before restore, expiry, and simulated loss of the executor on either side of
the scale commit. The recovered model checks synthetic state, parks a running
replacement once and records an alert without restoring H. It suppresses a
second park when the controller's finally runs after a denied scale and the
fixture still proves the first park holds.

This demonstrates the model only. The CLI has no shared stop record or
fenced writer. Its park patch lacks a version precondition and manual rollback
derives the epoch from the observed pod. The real reader ledger only tracks
read consumption and pins. The fixtures assume trusted inventory and a
settled remote result. They do not test real process death, delayed commits,
distributed durability, clock trust, revocation propagation, actual alert
delivery, administrator isolation or peer authentication. No end-to-end
exactly-once guarantee exists across the ledger, Kubernetes and Firestore.
