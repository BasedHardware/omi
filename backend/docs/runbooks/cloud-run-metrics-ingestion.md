# Cloud Run application metrics ingestion

## Production cutover and rollback (SCA-9660)

**Hold both reader rollout and removal until the decision and delivery gates pass.**
The direct path is the Cloud Run loopback GMP sidecar, Cloud Monitoring,
`prod-omi-gmp-query-frontend.prod-omi-monitoring.svc:9090`, then Grafana
`gmp-cloud-run`. The frontend shares the LB/Firestore exporter's identity.
Keep that release, service account, dev values and every sidecar intact.
The old sync-only dispatch is retired. Do not rerun historical dispatches.

### What merging does by itself

A merge to main applies the Core Features, Translation and Resilience dashboards
to production Grafana (`grafana_dashboard_provisioning.yml` push job). It does
not apply alert rules, recording rules or the scrape config. Three of the seven
rules that the Pusher `prepublish` gate compares with main
(`verify_pusher_live_alert_route.py`) change here, so **production Pusher
releases fail that gate from the merge until step 3 applies the rules**. Run the
step 1 and 2 checks against the reviewed head before queueing, then merge and
apply in one window. A Pusher rollback that reimports rules from a pre-merge
commit restores local readers: reapply current main before step 4.

**Listen and Pusher must roll after the rules apply.** The Firestore read-step
alert now reads `omi_firestore_documents_per_operation` in GMP, so this change
removes that family from both charts' `unreadFamilies`. Until both releases
roll, the warning sees Cloud Run only. Read back GMP series for
`prod-omi-backend-listen-bulk` and `prod-omi-pusher-bulk` before step 4.

### 1. Establish the baseline without writes

Release owns the following operations. Pin reviewed main, serialize monitoring
changes and cancel pending copy-back jobs. Verify context
`gke_based-hardware_us-central1_prod-omi-gke`, namespace `prod-omi-monitoring`.
Save the three current Helm revisions, user values, manifests and pinned chart
archives privately. Verify ownership, versions and image digests. Save the
actual Core Features PrometheusRule and Grafana alert, policy, contact and
dashboard definitions. Compare the full stack render including GMP overlay,
stats-proxy hash and PVC retention to live. Stop for unrelated drift.

* Inventory **all** Grafana rules, folders, dashboards, library panels and
  variables through the authorized reader. Include inherited datasources,
  mixed targets, hidden queries, paused rules, name regexes and unqualified
  metric selectors. Resolve recording rules transitively from both replicas'
  `/api/v1/rules`. Check local API consumers too. Compare effective job filters
  with the live exporter prefixes, metric rewrites and service namespaces.
  An empty search for the job string alone cannot establish zero readers.
* On Dec 18 both Prometheus and the Google API were readable. The Dec 16
  provisioning backups (run 49880125180) showed 27 extra census-age definitions
  and 38 dashboard candidate queries. Reconcile current unknown UIDs and drift
  first. A backup cannot establish today's live Grafana state.
* Check for the dormant `OmiBatchQuarantineGrowthHigh` definition. It was absent
  from live Prometheus. Its separate `batch-projection/quarantine-gmp.yaml`
  retains the 24h threshold for a managed evaluator. Leave it uninstalled if
  absent. If active, stop until its existing delivery route and decision
  equivalence have been proved through the managed evaluator. The other
  projection rules stay local. Queue-flow GlobalRules already evaluate in GMP.

### 2. Require decision and route parity before provisioning

Through Grafana's `/api/datasources/proxy/uid/{prometheus,gmp-cloud-run}/api/v1/query_range`
compare each old and candidate query at identical timestamps for at least
24h after full lookback warm-up. Use the actual evaluation interval and
include quiet, incident, handoff and reset periods. Compare dimensions, values,
counter resets, histogram buckets and branches. Evaluate Grafana math, missing
series, no-data/error handling, pending and recovery per instance. Check
`alerts/datasource-health.json` and both frontend replicas across token renewal.
Shared gaps, warnings, timeouts, query truncation and changed firing times
block removal. Probe missing namespaces and a stale publisher separately.

#### Replay with the authorized Grafana reader

From the reviewed checkout, supply the current provisioning rules array
or grouped Grafana export as `live.json`. Save the pre-migration source to identify the changed UIDs.
Use the scheduler's actual tick phase and interval in whole seconds for each
UID in `schedule.json` (for example `{"example-uid":{"interval":60,"anchor":1797555600}}`).
An anchor is a scheduled evaluation time in Unix seconds, independent of
when an HTTP query finished. If cadence changed, split the window. Never
substitute the dashboard step or notification repeat interval. Provide the
read-only credential through the approved environment injection for
`MONITOR_GRAFANA_TOKEN`. Keep exports private.

```bash
git show 943b05e353b4:backend/charts/monitoring/alert-rules.json > before.json
python3 backend/scripts/compare_cloud_run_readers.py --baseline before.json \
  --live live.json --schedule schedule.json --start 1797382800 --end 1797469200
python3 backend/scripts/compare_cloud_run_readers.py --baseline before.json \
  --live live.json --schedule schedule.json --start 1797469200 --end 1797555600
```

The read-only comparison warms pending state before each window, includes
both endpoints and emits one JSON row per changed reader. Expect **90 unique
readers per window**, including the 27 active census ages absent from the old
source export. Missing, paused or unreviewed age rules block removal. Re-run
both commands with `--controls` for the exact sync numerator and denominator,
eight device signals and baselines, positive reporting owners, idle leg and
worker clock, and each fresh nonnegative age before any legacy fallback. Require
real producer events and uninterrupted age coverage. Inspect stderr for
502s. The reader splits a failing range once at a tick boundary. A repeated
failure, null result, warning or annotation remains unproven. Record the
reported datasource, ref and UTC epoch range for targeted investigation.
Check `route_diff` independently of the decision counts. The two directional
firing counts can overlap when different instances fire. Differences, shared
empty ticks, missing schedules, unsupported queries and proxy errors give
a nonzero exit. Require the full UID set. Paused rows are hypothetical.
Compare instance eviction, NoData alerts, live state history and delivery
separately. This replay estimates condition and hold transitions and cannot
certify those Grafana behaviors.

#### Dec 22 replay and release conditions

One 24h replay of 90 changed readers (ending 2026-12-22 07:23 UTC, ro
Grafana reader, anchors from each rule's `lastEvaluation`) returned 88 rows,
two blocked on an empty matrix (`omi-batch-idle-50d`, record pending age) and
no route differences. Release decides these before step 3:

* `omi-census-stocks-blind` (critical, human) is inactive live only because the
  provisioned expression cannot go positive. Main's own corrected expression
  would have fired 291 of 1,414 one-minute ticks; this direct version fired 386
  of 1,440. Applying either pages until the census covers every stock.
* `omi-finalization-pair-stock` (warning, agent) picks the newest replica, so
  its zeros land on different ticks: firing 585 minutes against 902 live, with
  the condition true on 1,231 against 1,238 ticks. `-drift-stale` was 84
  against 120.
* The census age differences are candidate-only firing from the approved
  `KeepLast` policy.

#### Dec 21 release hold

Keep both exporters at 120s. Use the Dec 20 release at `d2865759207e`
(run 50580272644) as the reference for the 33 census definitions. Refresh
the live inventory before replay and check for intervening approvals.
Require all 33 routes to match. Only input A of the two blind rules should
change, as described below. The census scope selects 30 generated rules and
three named warnings. It must leave all 27 age rules untouched.

Only the full cutover includes `alerts/batch-census-age.json`. Check all 27
live age definitions against the reviewed hashes from `e94f1d96ee20` before
changing their queries. Keep their UIDs, 10m holds, thresholds and routes
(12 human pages and 15 muted agent rules). The `result_ready` annotation
reflects the registry's `provider_intent.settled_at` clock. Never pause the age rules.

The approved age policy change is `OK` to `KeepLast` on NoData. Verify both
policies in the replay output. Query A must return no series for a missing,
expired or negative age, including `-1` on `batch:record_pending`. Test a gap
before any breach, during pending and while firing. No gap starts a breach
or clears a page. [Grafana 13.1.3](https://github.com/grafana/grafana/blob/v13.1.3/pkg/services/ngalert/state/state.go#L551-L573)
still advances an existing pending timer to its 10m deadline. Verify that a
fresh breach continues firing and a measured zero resolves. A window starting
in a gap needs earlier state history to establish the prior decision.

Read back **Age data gaps** on Pipeline queues. Verify each affected stock
appears there during loss and disappears on valid input. Check the complete
publisher loss and single undated stock cases separately. A real zero is a
valid input. The table has no delivery route. Require uninterrupted usable
ages on all 27 readers independently of the 61/61 stock check. Before any
rule edit, account for pending and firing instances in Grafana. A rule update
can reset state even when the UID is preserved. Hold if continuity is unproven.

On Dec 19 the live `omi-device-wedge-count-cap-prom` and
`omi-device-wal-backlog-over-cap-prom` rules were configured to page humans.
SCA-3922 on main mutes both. For this cutover, verify both use `gmp-cloud-run` with
`tier=page`, `audience=human`, `severity=warning` and no mute intervals.
Keep `Omi - Services Alerting (Telegram)`, grouped by alert name with a 5m
wait, 1h group interval and 24h repeat. Leave the other six shadows muted.
If either live route changes, stop and reconcile with SCA-3922 before applying.

Owners replayed the original 63 readers on `45a985b6fd18` with 26 and 11
firing differences by reader in the two windows. These are simulations, not
delivery receipts. The additional age readers and the changed stocks join
require a fresh comparison. Reconcile every directional difference before
release, including differences on the following readers.

| Reader | Dec 16–17 | Dec 17–18 | What to check |
| --- | ---: | ---: | --- |
| Stocks | 126 | 1,441 | The old subtraction returned −58. Keep the same-replica completeness correction and 15m hold. Require 61/61 and a separate stocks page receipt. |
| Held row | 127 | 75 | Coverage differed on 54 then 28 ticks. Gaps reset the 10m per-leg hold. Keep the six-hour threshold. |
| Projection drain (paused) | 153 | 90 | Only input C moved. The same 54 then 28 condition differences restart a 15m hold. Leave paused. |
| Unpublished unit | 14 | 6 | A and B moved. C and F stay local. One clear tick resets five minutes of pending in the second window. |
| Enrichment fresh dwell / record pending dwell | 19 / 16 | 0 / 0 | Verify handoff and input gaps in the earlier window. |
| Chat critical | 26 | 16 | Later window had one live-only and 15 candidate-only firing ticks. Compare counter resets and increases in both burn windows. |
| Chat warning | 170 | HTTP 502 | Repeat through both proxies. Keep the long lookbacks and 15m hold. |
| Pair stock / stale | 149 / 153 | 412 / 28 | Check the newest clock per leg and same-instance bulk payload. In window two, 25 condition differences become 412 stock firing differences after the 30m hold. |
| Firestore read step | 1 | 58 | Identify which families crossed both filters and check replica selection against the earlier 13-tick result. |
| Scrape / egress | 545 / 260 | 0 / 0 | Old exporter availability and direct backend-sync / backend coverage measure different failures. Require explicit acceptance and loss probes for each namespace. |
| Journey signal dead | 27 | 0 | Check both gateway volume gates and accepted traffic per journey. |

For held, drain and unpublished, inspect the newest worker clock and matching
payload on each side of every handoff. Both backend-integration and GKE
published in both windows. Never fill a missing leg from an older replica.
Preserve the 1,200s freshness limit. For chat, the Dec 17 04:39 UTC one-hour
failure and acceptance increases were 4.083/45.349 locally and 4/47.436 on
GMP. These fall on opposite sides of 8.64%. Changing the threshold would
hide a measurement difference.

Keep `omi-census-snapshot-blind` active at **age > 900s with zero pending**.
The direct query scopes the same age calculation to backend-sync. Missing
input still returns 1e9. Retain the Goal Pipeline agent warning on the shared
`Omi - Services Alerting (Telegram)` receiver with `omi-tier-silent`, 30s wait,
1h grouping and 24h repeat. Verify a firing remains silent without Bark
and record the incident separately. A definition match cannot prove delivery.

For `omi-census-stocks-blind`, keep the unmuted critical human page, 30s wait,
5m grouping and 4h repeat. The accepted same-pass count correction changes
input A only. Check that `max` removes replica labels after selecting the
newest pass. With 61 registered stocks, 59 complete readings must return 2
and 61 must return 0. A missing registry, snapshot or all readings must
produce NoData. Keep `$A > 0` for 15m and Alerting on NoData. Verify the
stocks page with an independent human delivery receipt.

Both worker deployments and Cloud Run `backend-integration` had
`BATCH_ALLOWANCE_IDLE_PROMOTE_ENABLED=off` on Dec 19. The promotion scan
publishes the idle age with a 1,200s expiry. The other held legs cannot
stand in for idle backlog. Check the raw `leg="idle_backlog"` series, then
verify the same instance survives the alert's newest-clock join. Promotion
and timeliness use separate leases. In both the live and GMP expressions,
a breach on the promotion worker disappears if another worker owns the
newest timeliness clock. Require a positive control across a leadership
handoff and reconcile any change to this policy with Pipeline.

Verify dispatch increments for `enqueue_uncertain` and total attempts. The
counter has a declaration but no increment site in the reviewed backend.
For legacy sync transcription require real job outcomes and the 200-job
volume gate. For each device signal verify a covered hour with positive
reporting owners, current counts and baseline counts on the same replica.
The collector omits those per-signal gauges when no owners report. Do not
accept matching empty results as evidence of functioning detection. Firestore had source samples on both sides, but different
families crossed the doubling and 100/s filters. Compare 2h rates and their
24h offsets. Keep all thresholds intact.

Require a completed scheduled pass with count, oldest age (including the
documented −1 sentinel) and an observation timestamp equal to the winning
snapshot on that replica. A failed sample can retain a recent reading from
an earlier pass. SCA-9670
owns the failed aggregations for `batch:committed`,
`batch:ready_runnable` and `batch_projection:completed`. A fresh snapshot
alone is insufficient. Keep the companion alarm for a fresh lifecycle leg
with no matching bulk value. Owners accepted these two detection corrections.
Reconcile the other differences and replacement probe semantics separately.

### 3. Move readers with both copies still serving

1. Verify snapshot silence, no Bark wake and the SCA-2119 incident record.
   Verify stocks and both device pages independently. Require a completed scheduled
   census with 61/61 fresh keys, units, oldest ages and observation clocks,
   snapshot age below 900 seconds and per-stock observations below 1800.
   Test loss and recovery on isolated fixtures. Verify all 27 age rules remain
   active on the same UIDs. Never pause or retire them during this cutover.
2. Use the protected `grafana_dashboard_provisioning.yml` production writer
   on reviewed main with `alert_scope=all`, `scope=full` only after approving
   the full diff. Preserve its backups. Read back split/combined UIDs, both
   datasource fields, labels, pending, pause state, notification settings,
   mutes and actual delivery receipts. Check Core Features 8 and 84, Resilience
   3, 7 and 14, Fleet, Translation and the census board at short and long ranges.
   Keep local GKE targets and local branches of mixed alerts intact.
3. Apply the reviewed `core-features/recording-rules.yaml` only after checking
   downstream readers. Both live replicas previously still had journey,
   client-journey, summary-vector and subscription recordings. Verify their
   removal on both replicas and preservation of Listen and gateway recordings.
   Repeat the inventory and shadow. Require zero active dependencies and
   fresh direct data for the entire observation window before continuing.

### 4. Retire only the two copies

The `monitoring-copyback` entry in omi-workspace `infra/deployer/config.json`
must stay `enabled: false` (observe only); delete it after the uninstall.
Release rechecks the saved revisions. Review the exact Helm resources before each uninstall.
Keep history for recovery. Stop at the first error or reader regression.

```bash
set -euo pipefail
ctx=gke_based-hardware_us-central1_prod-omi-gke
ns=prod-omi-monitoring
for release in prod-omi-cloud-run-sync-metrics-exporter prod-omi-cloud-run-metrics-exporter; do
  helm --kube-context "$ctx" -n "$ns" uninstall "$release" --keep-history --wait --timeout 10m
done
```

Verify both Deployments and Services absent. Then dispatch protected
`gcp_cloud_run_metrics_egress.yml` on reviewed main with `environment=prod`,
`import_grafana=false`, pager and adapter flags off and no rollback revision.
The stack step refuses to drop the scrape while either Deployment exists.
Read back the live config and targets on **each** Prometheus replica after
reload. Require zero `cloud-run-application-metrics` jobs/targets, no new
bridge samples after staleness, both frontend replicas healthy, and unchanged
LB/Firestore, adapter, HPA, canary and delivery health. Historical series
can persist through retention. Record revisions, timestamps and readbacks.

### Rollback at any failed gate

Use the private backups as comparison evidence. For Grafana, submit a
reviewed forward fix on main that preserves #29363's retirement exclusion,
the released routes and provenance. The workflow rejects `restore` for
`alert_scope=all`. Use `alert_operation=apply` on the reviewed fix and
verify the affected definitions. After removal first restore both
exporters from the saved deployed revisions using the authorized Helm rollback
path or the exact archived charts and values. Restore the previous scrape
configuration with a reviewed stack render retaining PVCs, replica count,
frontend and stats-proxy hash. Never blindly roll back the entire stack.
Check both releases and targets, fresh normalized samples, complete long
windows, census keys and routes before restoring any dependent reader.
Repeat definition and delivery checks. Do not re-enable the retired deployer.

## Original rollout evidence

Repository evidence:

- `backend/charts/monitoring/README.md` and the prod values define only GKE pod pulls plus the Stackdriver bridge. Before this change the exporter prefixes were only the two `loadbalancing.googleapis.com` metrics.
- `backend/routers/metrics.py` rejects a missing or wrong `METRICS_SECRET`. The main backend deploy currently binds that secret. `desktop_backend.py` did not mount the metrics router, and neither desktop Cloud Run workflow bound the secret.
- `backend/charts/monitoring/kube-prometheus-stack/*_omi_monitoring_values.yaml` scrape the existing Stackdriver exporter every second. Importing per-instance application series through that release would multiply Cloud Monitoring API reads unnecessarily, so this change adds a separate 30-second exporter.

Live evidence collected on 2026-08-21:

- `gcloud container clusters describe` reports `managedPrometheusConfig.enabled: true` for both `dev-omi-gke` and `prod-omi-gke`. Both clusters contain `gmp-system` and `gmp-public`; dev has a running operator and 10 managed collector pods, while prod has a running operator and 26 collectors.
- `gmp-public` contains the GKE-managed DCGM exporter and kube-state-metrics `ClusterPodMonitoring` resources in both environments. This proves the operator and Kubernetes discovery path are active, but those collectors discover Kubernetes targets, not Cloud Run instances.
- `backend` and `desktop-backend` each had one Cloud Run container with max scale 100. Backend had `METRICS_SECRET` and always-allocated CPU; desktop-backend had neither. A public URL scrape therefore cannot enumerate either service's instances.
- The Cloud Monitoring API already contained `prometheus.googleapis.com/*` descriptors from GKE's managed collector, proving GMP storage is active, but it contained zero `prometheus.googleapis.com/omi_*` descriptors.
- The live prod Stackdriver exporter is v0.18.0. Its deployed arguments contain only the two load-balancer prefixes from the repository values, and its GSA has `roles/monitoring.viewer`.
- Live Helm ownership is asymmetric: dev Prometheus is release `dev-kube-prometheus-stack`, while prod is `prod-omi-kube-prometheus-stack`; the existing exporters are `dev/prod-omi-prometheus-stackdriver-exporter`. The deployment workflow encodes these observed names instead of deriving a nonexistent dev release.
- Grafana's GSA has `roles/monitoring.viewer`, but the live provisioned datasource list contains only Prometheus and Alertmanager. A direct Cloud Monitoring datasource is possible but is not the requested Prometheus ingestion path.
- Both projects have the Run, Monitoring, Logging, and Secret Manager APIs enabled. Both Cloud Run services use the Compute Engine default service account; each runtime account has project-level `roles/secretmanager.secretAccessor`, and its current `roles/editor` includes `monitoring.timeSeries.create`. A future least-privilege service account must receive `roles/monitoring.metricWriter`, `roles/logging.logWriter`, and access to `cloud-run-gmp-config` explicitly.
- Before the initial rollout, `cloud-run-gmp-config` did not exist in either project; the original helper created it and cached a content-hash label. The 2026-10-18 re-land below uses revision-local env configuration for the backend stack; legacy desktop/job callers require the existing secret and pin exact version IDs.
- `gcloud run services replace --dry-run` accepted the patched live dev exports for both `backend` and `desktop-backend`, including gen2, 1-vCPU collector resources, probes, secret volume, explicit traffic, and multi-container dependency annotations. No revision or traffic mutation occurred.

Google documents the Cloud Run GMP sidecar as its recommended Prometheus path. It performs a scrape after startup and at shutdown, which matters for short-lived instances, and writes metrics as `prometheus.googleapis.com/<name>/<type>`. The sidecar's `RunMonitoring` schema does not support authorization headers. Sources:

- [Google: Use the Prometheus sidecar for Cloud Run](https://cloud.google.com/stackdriver/docs/managed-prometheus/cloudrun-sidecar)
- [GoogleCloudPlatform/run-gmp-sidecar RunMonitoring implementation](https://github.com/GoogleCloudPlatform/run-gmp-sidecar/blob/main/confgenerator/config.go)
- [prometheus-community/stackdriver_exporter naming and metric-type behavior](https://github.com/prometheus-community/stackdriver_exporter#readme)
- [Google Cloud Observability pricing](https://cloud.google.com/stackdriver/pricing)
- [Google: Configure Cloud Run CPU limits](https://cloud.google.com/run/docs/configuring/services/cpu)

## Why the sidecar scrapes port 9090

The public port 8080 `/metrics` route stays fail-closed with bearer authentication. The Google sidecar cannot add that bearer token because `RunMonitoring.ScrapeEndpoint` exposes port, scheme, path, params, proxy, interval, timeout, and metric relabeling, but no authorization field.

The application therefore starts a second Prometheus HTTP listener bound specifically to `127.0.0.1:9090` when `PROMETHEUS_SIDECAR_PORT=9090`. Cloud Run containers in one instance share a network namespace, so the collector can reach it. Cloud Run ingress cannot. This avoids weakening the public route or trusting proxy-derived client IPs.

`backend/deploy/cloud_run_gmp_sidecar.yaml` keeps only `omi_.*`, includes only the service metadata label (the per-instance label is mandatory), and sets scrape limits. The deploy helper pins the collector image by digest, uses the service allocation below, preserves existing containers and ingress settings, refuses a service whose traffic follows `latestRevision`, and creates the final sidecar revision at zero traffic. Candidate acceptance still happens before any traffic shift.

## Backend collector CPU

The `backend` service collector uses **0.25 vCPU / 512Mi** with its existing broad
**30s** scrape configuration. Seven days of native Cloud Monitoring
`run.googleapis.com/container/cpu/usage` (2026-10-19..25, `container_name=collector`,
hourly `ALIGN_PERCENTILE_99`, then `REDUCE_MAX` across revisions) peaked at
**1.60 CPU-seconds per 60s sample**; 0.25 CPU supplies 15 CPU-seconds/minute.
The matching memory p99 peaked at **211 MiB**, so its 512Mi limit stays.
Application resources, billing mode, probes, scrape configuration and metric
families keep their existing settings. Desktop uses its separately qualified
profile below; jobs retain 1 CPU / 512Mi and sync retains its own profile.

On the 2026-10-24 billed backend CPU line ($14.80/day, total allocation 3 CPU),
the fixed-instance estimate is **$3.70/day, $111/30 days**. This is a model:
reducing the total instance CPU denominator can increase autoscaling and absorb
some savings. Book only the net service bill after instance growth is measured.

The lead owns rollout. Qualify a zero-traffic candidate in dev first, verifying
collector readiness and fresh metric timestamps at the same 30s cadence. Then
route production **5% -> 25% -> 100%**, holding each step for **one hour**, through
one peak-load window. Before expanding, compare the candidate with the old
revision for application request p95, live first-text p95, 5xx, collector probe
failures/restarts, and freshness of every currently consumed metric family.
Any p95 regression, new metric gap (>2 scrape intervals), readiness failure or
resource exhaustion stops expansion and routes traffic back to the prior
revision. Do not accept a latency/accuracy/speaker-label or Free-plan tradeoff.

Rollback immediately to the prior traffic-selected revision. For a subsequent
attachment, pass **`--backend-collector-cpu 1`** to
`attach_cloud_run_gmp_sidecar.py`; this restores the collector allocation without
changing the application. The default applies to the service named `backend`
in either project, so qualify dev before the production train. The lead must
use a candidate traffic ramp rather than the automatic 100% promotion path for
the first rollout. Complete the production ramp by **2026-10-28**, owned by the
lead, only if every gate passes; otherwise retain the old revision and report
the blocked saving. No production mutation is part of the sizing PR.

## Desktop collector CPU

The service named `desktop-backend` defaults to **0.25 vCPU / 512Mi** in either
project. The existing application allocation, broad 30s scrape configuration,
metric families, probes, secret delivery, billing mode and warm floor remain.
Other service/job profiles are independent. Pass **`--desktop-collector-cpu 1`**
on a subsequent attachment to restore the old collector allocation.

Native per-container metrics for 2026-10-20..26 (seven complete UTC days), hourly
`ALIGN_PERCENTILE_99` then `REDUCE_MAX` across revisions, peaked at **1.144
CPU-seconds per 60s sample** and **72.2 MiB** for the collector. The new CPU
allocation provides 15 CPU-seconds/minute. These are hourly p99 measurements,
not absolute burst bounds or runtime acceptance at the smaller allocation.
The application's matching CPU peak was 20.96 CPU-seconds/minute; do not reduce
its 1 CPU or 1Gi memory from this evidence.

The 10-24/25 **production** desktop CPU bill averaged **$2.7009/day** for app
1 CPU + collector 1 CPU. At fixed instance time,
`(1 - 0.25) / 2 * 2.7009` models **$1.0128/day, $30.4/30 days**. The separate
dev CPU bill averaged $3.0471/day, but its starting resource profile was not
readable under ro-prod; no dev saving is sized here. Smaller total CPU can
trigger earlier autoscaling. This is an estimate; book only D+1 settled total
service cost after checking instance time, CPU/memory and network give-back
against that baseline.

The lead owns the first rollout, **after the 2026-10-27 batch soak freeze clears**.
Merging the helper change triggers the existing desktop development workflow;
do not merge during the freeze. First validate the exact **app 1 + collector
0.25 CPU**, gen2, always-allocated CPU service shape in dev and qualify its
candidate readiness, fresh metrics and a representative load window. The
backend/sync control-plane receipts below do not validate this desktop shape.
Use the same **5% -> 25% -> 100%, one hour per step, including peak load**
production acceptance gates as backend above, with the desktop request p95 as
an additional gate. The first rollout needs the lead's candidate traffic ramp;
the normal automatic full-promotion path is not that qualification.
Complete by **2026-10-29** if every gate passes; otherwise retain the old
revision and report the blocked saving. No metric gap, live p95 regression,
accuracy or speaker-label regression, or Free-plan change is acceptable.

Before any candidate apply, capture every `status.traffic` revision/percentage
and keep its immutable revision. On regression restore that exact split with
`gcloud run services update-traffic desktop-backend --project=based-hardware
--region=us-central1 --to-revisions=<captured-revision=percent,...>`.
For the 2026-10-27 09:2xZ readback, the split was
`desktop-backend-00961-tsz=100`; refresh it before the lead's rollout. Preserve
the 1-CPU option for the next attachment. No production apply was run for this
proposal.

## Sync fleet cost profile

Only `backend-sync`, `backend-sync-backfill`, and `backend-integration` use
`backend/deploy/cloud_run_gmp_sync.yaml` as revision-local, non-secret collector
configuration. Their collectors use **0.08 vCPU / 128Mi**,
scrape every **60s**, and keep the existing sync exporter families plus direct
sentinel consumers: `omi_batch_pipeline_*`, `omi_accept_to_summary_seconds*`,
`omi_summary_terminal_total`, `omi_summary_debt_*`, and
`omi_live_session_transcript_outcome_total`, plus the Firestore reads loop's
`omi_firestore_billed_reads_by_{caller,origin}_total`,
`omi_firestore_caller_label_overflow_total` and `omi_fsr_leader_lease_total`
(about 270 series per instance on 2026-10-18). Since #23388 the fleet also keeps
that fix's cap-enforcement watch counters
`omi_stt_cap_dispatch_decisions_total{path,outcome,reason}` and
`omi_stt_cap_provider_audio_seconds_total{path,outcome,provider,allowance}`
(`backend/docs/stt-cap-dispatch.md`): every label is a closed enum, outcome is a
function of reason, and only the `sync` lane meters audio seconds on this fleet,
so they add at most ~70 series per instance (label-product bound 160 + 90),
realistically 20–30. Sync/summary/storage fallback series
remain; eagerly initialized live-STT fallback components are dropped. Backend
keeps its broad 30s configuration with the CPU allocation above; desktop uses
its own CPU profile above, while listen and jobs retain their existing profiles.

Since SCA-2067 (2026-11-13) the fleet also keeps the enrichment LLM cost/usage
families the SCA-1960 guardrail regression reads: `omi_conversation_llm_calls_total`
(attributable calls by bounded feature/outcome), `omi_shaped_agent_input_tokens_total`
(shaped input tokens by feature and cache kind), the `omi_notes_agent_*` counters
and histograms (runs, decisions, tokens, repairs, estimated cost, latency).
SCA-2057 proved all three were dropped by this keep rule even though
`backend-integration` emits them. The names are explicit, not a prefix catch-all; the worst-case bound is
~400 series per instance against the 15000-sample ceiling. The cost families are
estimates — the gateway ledger is authoritative — and an empty vector means the
family was not scraped, never that spend was zero.

The fleet and David gates currently read projection logs and durable job state;
the fleet gate also reads native `run.googleapis.com/request_count`. These paths
are unaffected by metric relabeling. Consumer changes must update the allowlist
and the coverage in `test_attach_cloud_run_gmp_sidecar.py` together.

[CPU guidance](https://docs.cloud.google.com/run/docs/configuring/services/cpu)
lists 0.08 vCPU as the minimum and additional restrictions for instances below
1 vCPU. [Multi-container allocation](https://docs.cloud.google.com/run/docs/about-instance-autoscaling#autoscaling_and_multiple_containers_sidecars)
is the sum of container limits. On 2026-10-18, dev `backend-sync` passed
`gcloud run services replace --dry-run` with the existing app **2 vCPU / 8Gi**,
collector **0.08 vCPU / 128Mi**, total **2.08 vCPU**, gen2, concurrency 20,
and `cpu-throttling=false`. 0.1 and 0.25 vCPU also passed; 64Mi was rejected
(minimum 128Mi). The exported service was identical before/after validation.
This is control-plane validation, not runtime scrape/load acceptance.

The backend-stack action validates both configs locally and checks the required
application secrets before any revision, binding, or traffic mutation. A missing
required secret stops the action; it is never auto-created. This catches the
late-discovered prerequisite class behind the #22089 failure without new IAM.

Backend, all three sync collectors, and `desktop-backend` (dev and prod) use `--config-env`: the helper puts the
literal RunMonitoring YAML in `OMI_GMP_RUN_MONITORING_CONFIG` on the collector only.
The digest-pinned image includes `/bin/sh` and `/run-gmp-entrypoint`. Its entrypoint
reads `/etc/rungmp/config.yaml`, not an OTel `--config=env:...` argument. A shell
wrapper writes the quoted env value to that instance-local file with `printf`,
then `exec`s the unchanged entrypoint. There is no `eval`, shared config object,
Secret Manager write, new image, or IAM requirement. The inherited config-secret
volume and its unused annotations are removed from the new candidate only.
Other application secret bindings and old serving revisions remain unchanged.

Concurrent deployments cannot overwrite one another's configuration because the
YAML belongs to each immutable Cloud Run revision. The backend keeps its broad
30s config; sync receives the filtered 60s config. Only Cloud Run Job callers retain
the existing-secret path: the helper requires that secret to exist and pins the
numeric resource returned by `versions add`, never a shared label or `latest`
lookup. They do not create secrets either. No collector config is sensitive;
future migrations should use the revision-local path rather than add secrets.

Instance billing (`cpu-throttling=false`) and application resources are unchanged.
Smaller total CPU changes the autoscaling utilization denominator; actual instance
counts and savings can therefore differ. Before production promotion, verify
collector readiness, memory/OOM/restarts and fresh retained metric samples under
load, including sentinel histograms and summary-debt timestamps. A 60s interval
adds up to 30s steady scrape delay; startup/shutdown scrapes still apply.

Rollback: restore the prior traffic-selected revisions, which retain their
original config and allocation. For the next deployment, restore the sync
1 vCPU / 512Mi allocation and broad 30s config while retaining `--config-env`.
Do not mutate or delete historical secret versions or change CPU billing as a
rollback shortcut.

## Counter, histogram, and label semantics

Every Cloud Run instance produces a distinct mandatory `instance` series. Counter queries must aggregate rates, never sum raw counters across time:

```promql
sum by (service_name, journey, outcome) (
  rate(omi_client_journey_terminal_total{project_id="based-hardware",location="us-central1",cluster="__run__",job="omi-cloud-run-application-metrics",namespace="backend"}[5m])
)
```

Do not add uid, conversation, request, or configuration labels. The runtime rollout
adoption families are the explicit revision-label exception; see
[runtime rollout export](runtime-rollout-export.md). `service_name`, bounded journey/outcome labels, and the required instance identity are sufficient. Revision/configuration target labels are explicitly disabled in the checked-in `RunMonitoring` config to avoid rollout-driven series churn.

## Local checks

Run the focused repository contracts first:

```bash
cd backend
pytest -q tests/unit/test_attach_cloud_run_gmp_sidecar.py \
  tests/unit/test_metrics_sidecar_server.py \
  tests/unit/test_desktop_backend_cors.py \
  tests/unit/test_render_backend_runtime_env.py \
  tests/unit/test_backend_runtime_env_validator.py \
  tests/unit/test_monitoring_telemetry_contract.py \
  tests/unit/test_monitoring_alert_rule_contract.py \
  tests/unit/test_cloud_run_metrics_egress_workflow.py
python3 deploy/compose_runtime_env.py --check
```

## Notifications job metrics

`gcp_notifications_job.yml` uses the same pinned collector/config-secret helper
with `--job`. A Job has a nested task template and no revision traffic.
[Job YAML](https://docs.cloud.google.com/run/docs/reference/yaml/v1#cloud_run_job_yaml)
puts secrets/start-order annotations on the outer execution template and
containers/volumes on its inner task template; the helper preserves this split. GMP
reads `K_SERVICE` for its namespace (see [upstream metadata mapping](https://github.com/GoogleCloudPlatform/run-gmp-sidecar/blob/main/confgenerator/util.go));
Cloud Run Jobs supply `CLOUD_RUN_JOB` instead, so the helper explicitly gives
only the collector process `K_SERVICE=$CLOUD_RUN_JOB` inside its wrapper
(without deploying a reserved service env name). The resulting GMP target
has `namespace=notifications-job` and `cluster=__run__`.

The pinned collector image contains `/bin/sh` and `/run-gmp-entrypoint`.
A shared in-memory completion marker bounds its lifetime: the application
keeps 127.0.0.1:9090 alive for 45 seconds after marking completion, and the
collector waits 35 seconds (at least one 30-second scrape) before SIGTERM and
flush. This avoids leaving a successful Job waiting on an infinite collector.
Job executions carry no startup probe: probes cannot reach the loopback metrics
listener. The collector shares the instance network namespace and can scrape
127.0.0.1:9090. The task timeout and 480-second cohort budget remain the stop
conditions for cohort work.
Check execution completion as well as collector export errors after rollout.

Measured 2026-10-12: Cloud Monitoring held no `notifications-job` series for
`omi_daily_summary_*`; the only series came from `backend`, which imports the
module and exports its zero-initialized children. The collector scraped the
job but every export failed with `Permission monitoring.timeSeries.create
denied`, because prod runs the job as `backend-jobs-runtime`, which has no
`roles/monitoring.metricWriter`. A rejected export never fails the execution.
Grant the role, then confirm that collector logs show no `PermissionDenied`.
Recap outcome health does not wait for this: it reads Cloud Logging metrics
(see the daily-summary runbook).

Check the daily-recap row through the direct datasource after job rollout.
The two log-based Cloud Monitoring alerts require only the notifications
workflow: sustained incomplete cohort rate for three hours, or a summary
heartbeat absent for 60 minutes under the always-on 15-minute schedule.
Absence policies need a previously observed heartbeat series; verify one
healthy execution after provisioning before treating that alert as armed.
