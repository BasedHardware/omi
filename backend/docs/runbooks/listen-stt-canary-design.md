# Listen canary ownership and image admission

## Weighted deployment canary (SCA-5567)

The weighted deployment canary uses separate backend services and stable
slot identities. Reserve `track=canary` for the coordinator-owned STT
experiment described below. Complete that experiment and drain its pods
before a weighted deployment bake so that only the recorded incumbent
revision feeds the control arm.

The rollout guard consumes simultaneous observations for the two slots.
Report `no_transcript` out of `no_transcript + transcribed` and the one-sided
99% Newcombe bounds. The STT trip uses a one-sided Fisher exact test of
the two concurrent arms. Trip at a tail probability of 1%
or less when the candidate rate exceeds the incumbent by at least the
smaller of 10 percentage points and half the incumbent's remaining
headroom. The trip floor is the smallest sample in the smaller arm at
which total candidate loss trips at the routed ratio. An incumbent at
100% failure has no usable comparison.

| Candidate share | Minimum bake | Trip floor at 60% incumbent | Trip floor at 77% incumbent |
| ---: | ---: | ---: | ---: |
| 10% | 10 min | 10 | 19 |

The 25%, 50%, 75% and 90% stages were retired on 2026-12-14. After the 10%
stage passes, 100% of new sockets go to the candidate.

At the 77% example, the first stage needs 19 sessions in the smaller arm and trips
only on total candidate failure at that floor. With the measured median
20-minute volume, 28 of 28 failures at 25% and 52 of 55 failures at 50%
would trip.
These examples illustrate detection limits. The November 26–29 baseline
contains real provider-path failures and does not identify live dispatch
or terminal branch on each session outcome. Keep the lane dark pending the
Release desk investigation and an incumbent instrumentation run.

The provisional socket-close ceiling uses the final five minutes of the
same window. Exclude planned drain closes, require 25 remaining closes per
arm, and trip when closes per observed socket-hour exceed three times the
incumbent's rate. Normalizing by exposure lets the arms carry different
weights without making a larger arm look less healthy solely from volume.
Health or capacity failure trips immediately. Promotion requires a complete
bake and both arms at or above the gross STT trip floor. The receipt reports
the fine STT bound. Stream errors and reconnects each have a stage-specific
floor and an upper-bound margin. The provisional defaults are 1,000 eligible
observations per arm and margins of 0.5 and 1 percentage points respectively.
Release calibrates those settings from SCA-6630 before enabling the lane.
Insufficient evidence or an exact-signal upper bound above its margin holds
the same share.

Supply `stream_errors` and `reconnects` on each receipt arm as
`{"bad": count, "total": eligible_count}` using the exact rollout counters
over the same window as STT. Older receipts without these populations
can still trigger rollback and hold if evaluated for promotion.

The read-only tools are `python3 -m scripts.listen_canary_preflight`,
`python3 -m scripts.listen_canary_guard RECEIPT.json`, and
`python3 -m scripts.listen_canary_routes SNAPSHOT.json --incumbent a
--from-share 0 --to-share 10`, run from `backend/`. The route plan carries
the snapshot fingerprint and preserves unrelated path matchers. The display path
`/v4/live-words` moves with the capture paths in their one rule; a separate display
rule or an undeclared path in that rule fails closed. The preflight
pools all aligned windows per signal and duration. Missing pairs suppress
the precision estimate.

The protected Listen workflow's `canary-permissions` mode runs only
the readback job, with the pinned main SHA and existing prod WIF identity.
The standalone readback checks the named map, slot A's backend and zonal
NEGs, whether the job identity can create a backend in the project, and
permission boundaries on `LISTEN_CANARY_DECISION_BUCKET`.
The first weighted stage brings up slot B with zero route weight and waits
for its standalone zonal NEGs. If its backend is absent, the job creates it
with the slot A settings, attaches the four slot B NEGs, and applies and
verifies the existing Listen Cloud Armor policy. Only then does the job
read back both slots' permissions and ask Release for its first decision.
Its receipt distinguishes a missing resource from an omitted permission
and refuses all unresolved results. The release owner can dispatch it
after workflow review and merge by setting `environment=prod` and
`expected_sha` to the exact current main SHA. A successful readback only
establishes the tested permissions.

Before the separately authorized permissions dispatch, Release seeds
`listen-canary/admission/v1/permission-probe.json` and
`listen-canary/permission-probe.json` in the decision bucket and records their
names, generations, sizes, hashes and creation times. After the run Release
verifies the outside fixture's generation again, posts that evidence with the
receipt, and removes both fixtures. The job uses only `TestIamPermissions`
for storage. Its object rows report grants for the named fixtures and leave
existence to Release's evidence. Its bucket row tests list and create and
catches unconditional grants. Security uses the reviewed bindings to assess
object-prefix conditions. Overwrite requires both create and delete.

The zero-replica slot B overlay is
`backend/deploy/listen-canary-slot-b.values.yaml`. Render the existing chart
with the production values followed by this overlay and a pinned image,
under release name `prod-omi-backend-listen-slot-b`. The distinct release
selector and NEG keep it separate from the serving endpoints. It reuses
the existing workload identity and starts with HPA disabled.

The `weighted` dispatch requires the protected production environment,
an immutable image, the admitted main workflow SHA and
`LISTEN_CANARY_ENABLED=true`. The flag defaults off. Conventional deploy
and rollback use the live single-backend route to select the active release.
Private-env migration uses the serving release. Evidence and image-only
operations independently verify the settled route before using an exact
release name. Existing proofs without a slot identify slot A.
A rollback dispatch with an unfinished journal restores the recorded
incumbent, including during the 100% watch before commit. After commit it
verifies the promoted route and resumes draining the old incumbent.
Monitoring uses per-slot HPA and NEG coverage. The NEG exporter service
account needs `compute.urlMaps.get` for the named route so its alerts cover
only backends receiving traffic.

Release dispatches weighted mode with `omi-deploy-prod listen-canary SHA`.
The Release host retains the backend-listen change lease through the run.
For each forward shift the job uploads one immutable
`listen-canary-request-RUN_ID-ATTEMPT-FROM-TO` artifact. Release reads the
artifact during the run and updates the private decision object
`listen-canary/admission/v1/RUN_ID/ATTEMPT.json` with a generation precondition.
Both sides configure `LISTEN_CANARY_DECISION_BUCKET` to the bucket named by
Release and Access. The job reads only the exact object through its existing
GCP workload identity. The deploy job's GitHub token permissions are unchanged.

The object and decision bind the workflow SHA, run and attempt. The decision
also binds the transition, its nonce and the request deadline. The job
records consumption and the generation in the conditional rollout journal
before writing the route. The decision must be used before the request
deadline, and the stage remains under its recorded lease and minute-by-minute
withdrawal checks during the bake. A denied, unreadable or mismatched decision
or a timeout restores the recorded incumbent. Rollback makes no request.
Release checks the final `listen-canary-receipt-RUN_ID-ATTEMPT` artifact for
the verified serving slot and digest.

The 100% step follows a successful 10% comparison and starts a 5-minute
watch against the last incumbent reading. After that watch, the promoted
slot serves and the old slot drains actively. When the old slot's backend
service keeps removed endpoints for at least 300 s
(`connectionDraining.drainingTimeoutSec`), the adapter scales the old slot
to zero. Each pod's preStop then closes its sockets with `1012` over 20 s
plus 240 s, and the adapter waits at most 420 s. With a shorter LB drain it
keeps the passive wait for zero sockets. Both slots must expose the exact
reconnect and stream-error series after the instrumentation roll
before activation. Release records the 24-hour follow-up reading.

## Coordinator-owned STT experiment

`backend/scripts/render_listen_canary.py` renders **only** the chart's Deployment,
renames it `prod-omi-backend-listen-canary`, pins a registry digest and fixes
replicas. Prod requires an explicit coordinator-captured main Deployment
snapshot: its pod template preserves live Helm/env overrides as well as
resources, probes, node scheduling, service account,
secrets/config refs, scrape annotations and graceful termination. The caller
reviews the YAML before applying it. No cluster calls occur while rendering.

| Option | Assessment |
| --- | --- |
| Optional second Deployment in main chart/release | Small template, but routine upgrades supplying the checked-in disabled values remove it. `helm.sh/resource-policy: keep` leaves ambiguous ownership/stale config and is not an enablement authority. Requires durable overrides in every release writer. |
| Separate coordinator-applied chart render (chosen) | No new Helm release object or workflow input; main upgrade/rollback cannot prune the separate Deployment because it has never been in that release manifest. Digest, replicas and env remain pinned. Removal is one ordinary Deployment deletion. |
| Separate Helm release | Can work, but stock chart releases change Service instance labels and create extra Service/SA/Ingress/HPA. A chart refactor solely for this is larger. |

The canary uses both existing Service selector labels and adds `track=canary`
to its own selector/pods. Main's historical selector is broader; its immutable
selector cannot be narrowed on an existing Deployment. Distinct Deployment and
ReplicaSet ownership fences keep reconciliation separate. **Do not orphan the
canary ReplicaSets** or strip their owner references: the broader main selector
could then adopt an orphan. Test contracts cover the rendered controllers and
Service selectors, not a claim of observed production distribution.

Main HPA targets only main; it does not scale canary. Production pod discovery
copies Kubernetes `track` into the target label `listen_track` on every
`backend-listen-metrics` series, including `up`. The adapter's listen series
and averaging queries select that job/namespace and exclude
`listen_track="canary"`. Main pods with no track label remain eligible. Canary
metrics stay in the same scrape job, so fleet health watches still include
canary harm. The existing PDB's broad selector includes canary pods; check main
readiness and capacity at each step.

The coordinator must deploy **both** monitoring values changes before creating
canary pods: the production kube-prometheus-stack scrape config and the
production prometheus-adapter rule. The listen deployment workflow deploys
neither. Follow the linked rollout card's monitoring prerequisite, verify live
config and external metric, and remove canary before rolling either back.

Use an escaped exact pod-name regex for canary PromQL; the scrape still copies
pod name and namespace. `listen_track="canary"` is an additional isolation
verification selector, not a substitute for pinned pod identities/exposure.
Both canary endpoints join the existing Service/NEG. Balancing
is by ready endpoints for **new connections**, with LB locality/capacity effects;
long sockets do not move. Observe actual accept counts instead of inferring
session share from replicas. GKE NEG health attachment must be checked live.

Routine Helm runs never manage this Deployment, but shared ConfigMap/Secret/SA
changes still affect it (env on pod replacement; mounted secrets independently).
Record their revisions and refuse unrelated STT configuration changes during
the bake. Regenerate from the same reviewed chart source for expansion; do not
silently render a newer main chart. Review routine deploy changes, refresh pod
identity/exposure after restarts, and preserve simultaneous controls.

Keep the initial control snapshot for every expansion render. A new snapshot
would silently change canary configuration. Compare the initial snapshot with
main immediately before apply; if a routine deploy changed STT settings,
HOLD/review rather than continuing with unlike controls. Snapshot capture is
read-only deployment metadata, never customer documents or secret payloads.

## Image facts verified from the current workflows

- `gcp_backend.yml` has `release_sha`, no arbitrary build branch. Both prod and
  development require a full SHA that is an ancestor of fresh main, plus a
  successful main push Release Eligibility proof. Break-glass relaxes the proof
  only, **never** the ancestry guard; do not use it for this rollout.
- `gcp_backend_auto_dev.yml` is driven by successful main Release Eligibility
  workflow runs, re-admits the newest eligible main commit and builds that SHA.
  It cannot build #20391's unmerged head.
- `gcp_backend_listen_helm.yml` checks out the dispatch commit for prod
  (requested branch for dev), never builds an image, and requires a prod image
  tag to be an ancestor of main. Its dev branch input is a chart source, not a dev image factory.
- The deploy composite builds/smokes/pushes
  `gcr.io/<compute-project>/backend:<git-short=7-sha>`. `cloud-run-only` still
  builds and promotes Cloud Run; `all` also rolls listen. There is no build-only
  dispatch here. Tags are naming conventions, not registry immutability; the
  manual canary uses the resolved `@sha256` digest.

Recommend **merge to main inert**, dev-build/soak, then canary active. The prod
GKE nodes' ability to pull the dev registry image must be verified by the
coordinator; do not add IAM. If they cannot, use an existing prod digest built
from that SHA or obtain scoped approval for the existing prod Cloud Run release
that also builds it. Do not hand-build/push a production image outside Actions.

## Request to #20391's author (not implemented on this branch)

The report's earlier `9271b67fcc` head has since advanced and the branch is
still moving. Resolve its final head/CI at qualification time; preserve report
§8 gates and review the actual final diff. The inspected branch has no complete
default-off switch. Shadow mode and a zero-percent ramp leave cross-provider recovery active.

Have its author add `STT_FAILOVER_RECOVERY_ENABLED`, default **false**, keeping
the prior receiver/replay/adapter/rejection behavior for false/unset. True must
cover the new owner controller, shared dial budgets, bounded replay/writer path,
capture birth/deadline handling and 429 breaker behavior; gating just the
receiver leaves shared adapter/chain changes active. Preserve flag-off rollback
through the attended rollout. Set code, dev/prod chart and runtime defaults
false and add flag-off baseline equivalence plus flag-on existing matrix tests.
This is a multi-module implementation/review, not a one-line env addition;
the author owns it because only they should revise the recovery PR. An estimate
in lines would be misleading until the strategy seams are chosen. The canary
renderer supports explicit env overrides; the soak manifest sets the proposed
flag true. **They do not establish that the image recognizes it.** Coordinator
must verify that implementation before merge-first deployment. Full enablement
is a subsequent config PR aligned across chart and runtime overlay.

## Instrumentation receipt

Release pins the reviewed merge source and admitted digest, then uses the
approved Listen Helm path with the existing production gates. Keep
slot B at zero for the incumbent instrumentation roll. Record the dispatch
and drain bounds, the Helm revision, and continuous readiness intervals for
every serving pod, including the retiring revision. Retain the source records
for the readiness intervals with the deployment evidence.

From `backend/` with the read-only `OMI_PROMETHEUS_TOKEN`, run
`python3 -m scripts.listen_rollout_receipt INPUT.json > receipt.json` once
the final observation has had 150 seconds for settlement and another 120
seconds for ingestion. The JSON input uses the following fields.

- `run_url`, `control_sha`, `image_source_sha`, `image_digest` and
  `helm_revision` from the approved roll.
- `dispatch`, `drain_end`, `start` and `end` as ISO 8601 UTC timestamps.
  Choose a stable 5–30 minute observation window aligned to UTC five-minute
  boundaries. The same bounds apply to each arm.
- `arms`, a map from serving slots to their pinned pod-template hashes. Supply
  only slot A on the dark incumbent roll. Supply both slots for a simultaneous
  parity reading.
- `pods`, the complete rollout inventory from five minutes before dispatch
  through the final scrape observation. Each entry contains `pod`, `backend`
  (slot), `revision` (pod-template hash), `ready`, and an optional `retired`
  timestamp. Include retiring pods through the end of their serving interval.
- Optional `guard_stage` for a two-arm reading, with the pinned
  `candidate` slot, `share` percentage and the release controller's independent
  `capacity_healthy` boolean. Extract `guard_evidence` from a complete receipt
  and pass it to `python3 -m scripts.listen_canary_guard`.

The command exits 2 and emits a partial receipt when evidence is incomplete.
Per-revision scrape counts use the dispatch-pinned inventory and verify fresh
successful scrapes and fresh Redis snapshots at 15-second evaluation cadence.
The stable-arm counters use sampled endpoint deltas. Existing STT and close
families are included for comparison using Prometheus `increase` estimates.
The session-branch rows join actual live provider dispatch and explicit
STT initialization/terminal branches to the existing session outcome at the
same session seam. `no_transcript` with an ordinary terminal branch still
needs investigation. Its cause cannot be read out of a close code.

The selected slot is assigned by the workload. Upgrade observations include
ASGI refusals and exceptions before accept. Upgrade failures that stop at the
load balancer before reaching a pod require independent load-balancer
evidence. A capture resumes when the same authenticated capture ID sends
decoded audio within 120 seconds of an observed end. Correlation uses a
short-lived opaque key in Redis. The original slot and revision stay on the
settled event. Missing capture identity and ambiguous ends remain
unclassified. The SIGTERM drain marker plus a 1012 close identifies planned
drain, with distinct outcomes for a resumed capture and a drain without a
capture ID. The latter is unclassified for the fleet reconnect rate. The
receipt contains aggregate counts only.

The two-arm reconnect comparison uses reconnected plus ended as its eligible
population. The 95% classifiability gate covers all ends per arm and includes
planned drains without a capture ID among the unknowns. The fleet maximum
evaluates five-minute windows at 15-second cadence from dispatch through drain,
includes planned reconnects, and uses the same settlement offset for every
window. Deduplicate the shared socket-end counters by taking the maximum per
slot, revision and outcome across fresh exporters before differencing. Use
the same cadence and offset for the subsequent comparison.

On the first carrier install, a retiring revision without this instrumentation
leaves the dispatch-through-drain maximum blank. Keep that receipt for
readiness and stable incumbent evidence. A subsequent approved roll
with both revisions instrumented can supply the comparable fleet maximum.
The dark lane and protected permission gates remain governed by Release.
