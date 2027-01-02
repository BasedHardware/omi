# Firestore read attribution

`database/firestore_document_probe.py` counts billed-equivalent Firestore reads
for every process that imports `database/_client.py`. The patch is on the SDK
classes, so a later `firestore.Client()` in that process is covered. Recording
does no network I/O, adds no Firestore reads, and never raises into the caller.

The daily bill-reconcile coverage numerator is the cumulative JSON read ledger
emitted when `FIRESTORE_READ_LEDGER=1`. The service label is
`FIRESTORE_READ_LEDGER_SERVICE` when that is set, otherwise Cloud Run
`K_SERVICE` or `CLOUD_RUN_JOB`, otherwise `DD_SERVICE`. GKE listen and pusher
use `DD_SERVICE` (`backend-listen` and `pusher`). The ledger reuses the probe's billed
`amount` and `kind`, scoped to clients in `based-hardware`; unknown client
projects are counted and mark the day incomplete. It is sampled at p=1, so
sampling error is zero. `backend` and `backend-listen` must show a
snapshot in the last 15 minutes of the UTC day; other required services must appear
at least once. The Cloud Run service `backend-projection-pump` was deleted on
2026-12-11 (SCA-8585) and is absent from `SHIPPED_SERVICES`,
`COMPLETENESS_EXCLUDED`, and `REQUIRED_FROM`. Its historical ledger rows still
count toward the total because `reduce_ledger` does not filter by membership in
`SHIPPED_SERVICES`. `pusher` stays in the shipped set and its rows still count,
but prod pusher is still the pre-ledger image, so a missing pusher snapshot
is a recorded exclusion and does not make the day incomplete. Clear
`COMPLETENESS_EXCLUDED` in `backend/scripts/firestore_read_reconcile.py`
once a normal promotion is serving pusher on a ledger SHA. That puts the
loud missing-snapshot exit back. A cron job that exits earlier does not fail the
day. Crash loss after the last snapshot stays unquantified. Index-entry and other
billing-model bias is not quantified. The ±2% band is an operational allowance,
not proof that bias is under 2%.

Daily outcomes are `healthy`, `audit_required`, `accounting_failure`, and
`incomplete`. The reconcile workflow only reads billing and ledger logs; it
does not turn on Firestore `DATA_READ` audit logging.

The bill includes the entire App Engine `Cloud Firestore Read Ops%` family in
requests, including named databases and regional variants. The daily JSON
reports UTC hours with any project usage (`project_hours`) and with matching
reads (`read_hours`). On this continuously active project, fewer than 24 project
hours suggests `export_lag`. With full project coverage, `no_matching_reads`
calls for checking the SKU, service and unit filters and per-service export
timing. `partial_reads` means some read hours are missing. Hour coverage cannot
prove all adjustments have arrived. Only `billing_status=ready` allows scoring.
A failed request or malformed aggregate reports `query_failed`.

The separate Prometheus counter is `omi_firestore_billed_reads_total`. Do not add
`omi_firestore_document_reads_total`, `omi_firestore_query_operations_total`,
`omi_firestore_documents_per_operation`, or
`omi_firestore_document_reads_by_site_total` to it. Those answer different
questions and would double-count.

## Export parity and service identity

The tier and caller counters increment by the same amount in `_record()`.
Both Cloud Run GMP profiles must retain both names; retaining only
`firestore_billed_reads_by_*_total` silently removes the tier counter on sync,
backfill and integration services. `test_firestore_attribution_export.py`
exercises SDK responses, counter exposition and the actual keep expressions.
Tier resolution stays local and bounded; missing ownership is `unattributed`.

GKE `DD_SERVICE` names the JSON ledger, not Prometheus samples. The workload
charts set a static `service_name` pod label. GMP PodMonitoring and the
in-cluster Prometheus scrape jobs copy that label onto their samples. Seal
CronJobs carry their own pod identity for Alloy logs only; their pods are not
scraped. The sync-backfill-worker pilot carries the label and GMP mapping for
its future deployment.

The checked-in production seal-worker values set `runtimeEnabled: false`.
That worker serves its private metrics registry but performs no discovery or
claims, so it need not expose any lazy read-counter children. Both read
collectors are already registered there, and completed repair-child totals are
folded into the parent. Absent read series alone do not establish a scrape bug.

The probe observes snapshots consumed from the SDK, not every document the
server might bill after a caller abandons a stream. It must not drain streams,
enable Explain, or infer returned-document counts from a configured limit:
those change reads or invent counts. Fully consumed stream/get/transaction,
collection-group, limit and batch paths are covered by real SDK conversion
tests with only the RPC replaced. A fleet coverage residual alone does not
prove which of these paths lost documents. Processes that never install the
probe and non-Python readers remain separate coverage boundaries; admin server
reads, for example, emit their own log ledger rather than the Python counters.

## Kind and Cloud Monitoring type

| `kind` | Cloud Monitoring `type` | What is counted |
|---|---|---|
| `lookup` | `LOOKUP` | `DocumentReference.get` / `get_all` that returns a document |
| `not_found` | `NOT_FOUND` | the same lookups when the document does not exist |
| `query` | `QUERY` | documents yielded by a query, the one-read empty minimum, configured `offset` skips, aggregation batches, `list_documents`, `get_partitions`, and one read per `collections()` RPC |

`omi_firestore_billed_reads_by_caller_total` is the same reads with a
`module:function` caller and no tier label. The frame is the first product
function on the stack. `database._client`, `database.helpers`,
`database.read_boundary`, `utils.other.list_budget`, `utils.executors`, this
probe, and `google` / `asyncio` / `threading` / `contextlib` / `concurrent`
frames are skipped.

An AST scan of `backend/database` and `backend/utils` on 2026-09-23 found 921
functions that call a Firestore read. The cap is 1536, that count plus headroom
for routers, services, and new call sites. The set is not pre-created. A
well-formed caller that arrives after the cap is full is labeled `other` and
`omi_firestore_caller_label_overflow_total` increments. A non-zero rate means
new call sites are no longer named. Collection patterns are the allowlist in
the probe (`users/*/memory_items` becomes `users/memory_items`).

```promql
sum(rate(omi_firestore_caller_label_overflow_total[30m]))
```

The Grafana rule `omi-firestore-caller-overflow` (warning, agent tier) fires when
the label set folds: either `omi_firestore_caller_label_overflow_total` moves or
`omi_firestore_billed_reads_by_caller_total{caller="other"}` carries reads, held
for five minutes. The second arm also catches a malformed or frame-less caller
label, which folds to `other` without incrementing the overflow counter. Both
queries run on the managed `gmp-cloud-run` datasource: the in-cluster Cloud Run
bridge keeps only `omi_firestore_documents_per_operation` and
`omi_firestore_read_operations_total`, so a rule on the local `prometheus`
datasource would be blind to Cloud Run. The rule's enable selector is node D,
`vector(1)`, enabled by default; flipping it to `vector(0)` and re-provisioning
disables the alert, and restoring `vector(1)` re-enables it. The rule also ships
`isPaused: false`; pausing it is the operational switch. No actuator flips
either automatically. Fixtures that drive the real probe and evaluate the
committed rule live in `backend/tests/unit/test_firestore_caller_overflow_alert.py`.

An empty result on both arms is the expected healthy state: the
`caller="other"` bucket is created only after a fold, so the series is normally
absent. Absence is not a measured zero. When you run the verification query,
record `no series` rather than `0`, and do not report an empty result as a clean
live reading — the live attestation for this rule is a fresh consumed series from
the running alert consumer after the approved roll, not an empty query.

Custom-registry processes (the batch pipeline worker and the record-seal worker)
serve `utils/observability/firestore_probe_export.py`'s `COLLECTORS`, not the
default registry, so `omi_firestore_caller_label_overflow_total` is in that tuple
and in `COUNTER_SAMPLES`. Without it the precise overflow arm is blind to the
batch pipeline, which is the dominant reader.

## PromQL dashboard guidance (not the bill reconcile)

The stackdriver exporter publishes
`firestore.googleapis.com/document/read_count` as the gauge
`stackdriver_firestore_instance_firestore_googleapis_com_document_read_count`.
The gauge value is the count for a 60-second window. Use `avg()` across
exporter replicas and `avg_over_time(...) / 60` for reads per second. `rate()`
on that gauge is not a read rate. This dashboard comparison is not a 60-second
read-count error bar and is not the daily bill reconciliation.

Use a window of at least 30 minutes, and only after every replica of every
instrumented service is running this probe.

```promql
# QUERY coverage
sum(rate(omi_firestore_billed_reads_total{kind="query"}[30m]))
/
(
  avg_over_time(avg(stackdriver_firestore_instance_firestore_googleapis_com_document_read_count{type="QUERY"})[30m:1m]) / 60
)

# LOOKUP coverage
sum(rate(omi_firestore_billed_reads_total{kind="lookup"}[30m]))
/
(
  avg_over_time(avg(stackdriver_firestore_instance_firestore_googleapis_com_document_read_count{type="LOOKUP"})[30m:1m]) / 60
)

# NOT_FOUND coverage
sum(rate(omi_firestore_billed_reads_total{kind="not_found"}[30m]))
/
(
  avg_over_time(avg(stackdriver_firestore_instance_firestore_googleapis_com_document_read_count{type="NOT_FOUND"})[30m:1m]) / 60
)

# Overall coverage
sum(rate(omi_firestore_billed_reads_total[30m]))
/
(
  avg_over_time(sum(avg by (type) (stackdriver_firestore_instance_firestore_googleapis_com_document_read_count))[30m:1m]) / 60
)
```

Which code produced the QUERY reads:

```promql
topk(20, sum by (caller, collection) (rate(omi_firestore_billed_reads_by_caller_total{kind="query"}[30m])))
```

## Batch unit-budget and billed-step tickets (SCA-2189)

The batch cost recording group is [source-controlled separately](../charts/monitoring/batch-cost/recording-rules.yaml).
It evaluates the same settled rolling hour for reads and completed audio, with
a five-minute offset for Cloud Run sample arrival. Readers can query
`omi_batch_firestore_reads_per_completed_audio_hour` by `caller_group`.
`total` combines `batch`, `lifecycle`, and batch `erasure`. The separate
`packing_probe` group uses the probe's origin and represents measurement overhead.
Optional groups only publish when their series are observed.

The denominator sums unique fenced completion seconds, including silence,
across outcome and instance labels before converting to hours. The ratio is
absent below 50 completed hours or when the core read or completion stream is
missing. `omi_batch_firestore_cost_status` exposes `denominator_low` and
`telemetry_missing` explicitly. A ratio of zero requires an observed zero read
increase. `omi_firestore_attributed_read_coverage_ratio_1h` compares the entire
instrumented fleet with native billed reads, since native data has no caller
dimension. It requires all three native read types and at least 58 samples per
reported series in the aligned window.

The recording group is a GMP `GlobalRules` source artifact. Release owns its
installation and can withdraw the group independently of the existing alert
rules: dispatch `gcp_cloud_run_metrics_egress.yml` from `main` with
`scope=recording-rules`, `sync_sha=<main SHA>` and `sync_mode=preflight`, `apply`
or `rollback`. The same run carries `omi-queue-flow`; rollback deletes both. Qualify the settled series against the raw GMP inputs across GKE and
Cloud Run. Mixed binaries keep the same denominator. Older versions omit the
new packing series until they are replaced.

`FirestoreBatchReadsPerAudioHourHigh` (`omi-firestore-batch-reads-audio-hour`)
means batch reads no longer follow completed work: the rolling hourly ratio exceeds
60,000 reads/audio-hour for 2h, versus a 45,000 budget, with at least 50 audio-hours
completed in that hour. First query: compare
`sum by (caller) (increase(omi_firestore_billed_reads_by_caller_total{caller=~"(database|utils)\\\\.batch.*|database\\\\.record_partial:(commit|read)|database\\\\.record_wal_duplicate:(_read|_file_receipts|_completed_status|read)|routers\\\\.batch_pipeline:read_recovery_job|utils\\\\.conversations\\\\.lifecycle:register|utils\\\\.sync\\\\.cap_hold_reservations:read"}[1h]))`
with the same expression using `[1h] offset 1d`, then inspect
`sum(increase(omi_batch_pipeline_completed_audio_seconds_total{job="prod-omi-batch-pipeline-worker"}[1h])) / 3600`. The job selector keeps Go Batch audio (job `prod-omi-workerd`, same metric name) out of the denominator until Go's Firestore reads are in the numerator (SCA-10339).
Owner: Firestore cost owner, SCA-2173. A firing ticket on introduction is expected;
keep agent routing (no human page) until the ratio has been below 45,000 once.
Promotion is a separate reviewed change, not an automatic severity transition.

`FirestoreBatchReadsWithNoOutput` (`omi-firestore-batch-reads-no-output`) is the
complementary ticket: more than 10M batch reads in an hour with fewer than 50
completed audio-hours, sustained for 2h. Missing completed-output series count as
zero, so a stalled pipeline cannot hide behind division by zero. Start with the
same caller query and yesterday comparison, and check output telemetry before
diagnosing a stall. Exactly 50 audio-hours belongs to the ratio rule; exactly 10M
reads does not fire. Owner: Firestore cost owner, SCA-2173.

`FirestoreBilledReadsStep` (`omi-firestore-billed-reads-step`) means total native
billed reads in the last full UTC hour exceed 1.25x the median of the matching hour
on the previous seven days for 2h. First query: compare the caller query above
against `[1h] offset 1d`, then break native reads down by `type`. Owner: Firestore
cost owner, SCA-2173. Remove the batch caller filter for this fleet-wide step.
The native metric is a per-minute DELTA exposed as a gauge,
not a counter: the rule sums raw per-60s samples with `sum(sum_over_time(...[1h]))`,
never `increase()` or an extrapolated mean times 60. The 1ms offset belongs on the hourly
subquery (`[1h:1h] offset 1ms`), never on raw selectors inside it: GMP returns
NoData for that inner-offset form. Historical subqueries combine the daily and
millisecond offsets (`offset 1d1ms` through `offset 7d1ms`). Raw sums and coverage
use the same unshifted `[1h]` window. The pinned Prometheus 2.55.1 test engine
includes both range endpoints (61 minute-aligned samples before gaps), so its
numeric fixtures retain that engine's raw totals without extrapolation. The
outer offset selects the preceding aligned hour at the exact UTC boundary;
the new completed hour is selected on the next evaluation.
Each selected hour requires
all three read types and at least 58 raw samples for every series. Up to two
missing minutes are tolerated without inventing reads; 57 or fewer samples
make that hour unavailable. Coverage is checked before hourly alignment, on
the raw series rather than a resampled subquery that could conceal a gap.
An hourly-aligned subquery and `last_over_time` select the last full hour; seven
explicit daily offsets with distinct `day` labels feed `quantile(0.5, ...)`.
This avoids a `[7d:1d]` subquery, whose daily alignment samples UTC midnight rather
than the current hour. Only the two-hour pending duration is continuous; the
step input changes on UTC hour boundaries. The median requires all seven daily
samples (`count(...) == 7`) and a strictly positive median; partial history or
a zero median is never used as a divisor.
Missing history makes the median NoData, which this rule maps to Alerting after
its pending duration, routed as the same agent-tier ticket. The existing
unattributed-reads blind rule additionally covers missing/stale native data.

All three rules use the production-only `gmp-cloud-run` datasource, the existing
agent Telegram receiver, warning labels and ticket annotations, and are selected
by `live-alert-gate.json`. `isPaused=true` plus re-import disables an individual
rule. Rollback: revert the merge commit. No runtime flags or production writes
are required by the source change; release still requires independent review and
live GMP expression values, not just offline fixtures.

The existing checksum-pinned `check_record_token_lease_promql.py` local/CI hook
also runs `tests/promql/firestore_cost_budget.py`; no workflow change is needed.

### Scoped production provisioning and rollback (SCA-2189)

Release uses **Provision selected Firestore cost alerts**
(`firestore_cost_alert_provisioning.yml`), never the all-bundle dashboard workflow
for this outcome. It is manual, main-only, requires the `prod` Environment gate,
and shares the job-level alert lock with the existing live-alert importer; it
does not acquire the dashboard-bundle lock before Environment approval. Set
`source_sha` to the reviewed merged main SHA; a dispatch whose actual checkout
differs fails before contacting Grafana. Dry-run can select a subset; apply and
restore require all three UIDs above. Empty, wildcard, duplicate and every other
UID are refused. Start with
`operation=dry-run`; Release alone authorizes `operation=apply` after reviewing
the selected diff and effective ticket/mute route. No dashboard step or Business
credential is present in this workflow.

The scoped executor sends rule writes only to the selected UID endpoints. Existing
datasource canaries must already match committed definitions and pass read-only
query probes before a `KeepLast` rule can be applied; it never repairs canaries
or changes contacts, policies or mute timings. It snapshots hashes of all other
alerts and all readable Ops dashboards before/after and fails if that inventory
or any definition changes, including concurrent changes. This is an inventory
of the token's visible organization, not a claim of access to private Business
boards; those are protected by absent credentials and the mutation boundary.

Preserve artifact `firestore-alert-evidence-<run-id>` for 15 days: the exclusive,
0600 pre-write backup contains prior selected definitions and `created_uids`;
the receipt binds its SHA-256, originating run ID and apply operation, source SHA,
selected readback and non-target inventory hashes. Before restore, the workflow
fetches the run metadata through the Actions API and validates the workflow path,
main branch, dispatch event, source SHA, run ID, operation, target set and backup
checksum. A failed/partial write retains the backup and an incomplete
receipt; it must never be treated as acceptance. Before rollback Release reviews
that backup, then dispatches the same gated main workflow with `operation=restore`,
the identical selected UID set, and `restore_run_id` of the original scoped apply.
Restore also re-reads each newly created rule immediately before deletion and
refuses to delete it if its live definition changed since the apply. The receipt
records each deleted definition and hash. Restore refuses backup UIDs outside
the selected set, restores prior definitions/provenance, deletes only selected
UIDs that the original apply created, and saves a fresh pre-restore backup and
receipt. Code revert alone does not restore installed rules. Never run the
executor directly as a substitute for Release's production approval.

The existing `gcp_cloud_run_metrics_egress.yml` `provision-live-alerts` import
also writes alert rules and can include these UIDs. Both paths share the job-level
alert lock. The operation owner that performed a write owns its rollback; the
scoped restore artifact only rolls back a matching scoped apply run.

Independent Verify still needs the applied run/source and backup receipt, exact
installed expression comparison, unchanged non-target inventory, fresh ro-prod
expression evaluations and effective agent Telegram ticket/mute-route evidence.
`omi-tier-silent` is not proof of delivery. No local dry-run or merge completes
that production Done check.

## Unattributed-reads alert

`omi-firestore-unattributed-reads` in
`backend/charts/monitoring/alerts/firestore.json` fires when the same-window
coverage gap is above 3% for 30 minutes and resolves at or below 3%:

```promql
# A, instrumented reads/s (complete counter, GMP datasource)
sum(rate(omi_firestore_billed_reads_by_caller_total[30m])) or vector(0)
# B, billed reads/s (native Cloud Monitoring DELTA published as a gauge)
avg_over_time(sum(firestore_googleapis_com:document_read_count)[30m:1m]) / 60
# C, unattributed share; D fires when C > 0.03
($B - $A) / $B
```

Both sides use the same 30m window. `A` is the complete counter on the
`gmp-cloud-run` datasource (Cloud Run and GKE); the in-cluster Prometheus only
scrapes GKE, so a ratio computed there is not the fleet ratio. A missing
instrumented series reads as zero through `or vector(0)` and fires; a missing
billed series is NoData and is covered by `omi-firestore-metric-absent`.

Measured 2026-11-12T06:51Z on GMP `query_range`, 2026-11-02T06:51Z through
2026-11-12T06:51Z at 1h steps (241 points): the gap ranged 0.134-0.568 with a
mean of 0.321. Daily means were 0.274 (11-09), 0.196 (11-10), 0.163 (11-11) and
0.162 (11-12). No retained hour is at or below 0.03, so the alert is firing on
the current fleet; the resolve side is proven by fixtures, not by live history.
The 95% acceptance figure below is historical and is not the current
measurement.

The switch is the rule's committed `isPaused` flag: `false` (enabled) by
default, `true` to disable, `false` to re-enable, and the import path enforces
exact paused parity. The alert-rule selector is membership of the UID in
`backend/charts/monitoring/live-alert-gate.json` `uids[]`; it is present by
default and is listed in `PRODUCTION_ONLY_IMPORT_UIDS` because the
`gmp-cloud-run` datasource exists only in production. Neither switch changes
runtime read behaviour.

### Absolute read gap

`omi-firestore-unattributed-absolute` uses the same 30-minute inputs and
fires when billed minus instrumented reads stays above 579 reads/s for two
hours, about 50 million reads/day at that rate. A gap below 3% can still
cross this threshold. The absolute rule requires fresh LOOKUP, QUERY and
NOT_FOUND billed series. When billed coverage is incomplete, check
`omi-firestore-unattributed-reads-blind`.

Margin owns the cost and unattributed-read rules through SCA-3891. Their
agent-tier Telegram delivery is muted by `omi-tier-silent`. The hourly
Margin reconciler evaluates the read gap independently and reports to
SCA-3891. For a sustained gap, compare scheduled operator reads with the
native and attributed rates. Revert the source PR to roll back the rule.

## Acceptance

For dashboard investigation only, after deploy each of the three type ratios
and the overall ratio should be **≥ 95%**. A short window while old replicas
are still serving will sit below that. A ratio that stays below 95% after the
fleet is on this commit is a reader this probe does not see, or the
index-entry residual below. These ratios do not determine the daily bill
reconcile outcome.

## What stays outside the numerator

- Queries with two or more range fields, and kNN `find_nearest`, also bill
  index-entry batches the stream does not report. The document reads are
  counted; those extra index reads are not.
- `sum()` / `avg()` aggregations bill one read per 1000 index entries. The SDK
  does not expose that count, so the probe bills the one-read minimum.
  `count()` uses `ceil(value / 1000)` with a floor of 1.
- Cloud Functions and browser SDKs, listed below. Their reads remain in the
  billed denominator.
- A process that never imports `database/_client.py`.

## Processes

Importing `database/_client.py` installs the probe. These production
entrypoints do that before they read:

| Process | Entrypoint | Covered because |
|---|---|---|
| backend, backend-listen, backend-sync, backend-sync-backfill | `backend/main.py` | imports `routers`, which import `database` |
| backend-integration | `backend/main.py` | imports the same database-backed router process and is included in the required ledger service set |
| backend-projection-pump (Cloud Run service deleted 2026-12-11, SCA-8585) | `backend/main.py` (historical) | Absent from `SHIPPED_SERVICES`, `COMPLETENESS_EXCLUDED`, and `REQUIRED_FROM`. Historical ledger rows still count toward the total because `reduce_ledger` does not filter by membership in `SHIPPED_SERVICES`. |
| llm_gateway | `backend/llm_gateway/main.py` | Gateway still records provider accounting through its retained accounting boundary |
| desktop-backend | `backend/desktop_backend.py` | imports `routers` |
| pusher | `backend/pusher/main.py` | imports `routers.pusher`, which imports `database.users` |
| day3-reengagement-email-job | `backend/modal/day3_reengagement_email_job.py` | imports `database._client` |
| frame-request-retention-job | `backend/modal/frame_request_retention_job.py` | retention service imports `database._client` |
| notifications-job | `backend/modal/job.py` | `utils/other/jobs.py` imports `utils/x_connector.py`, which imports `database._client` |

`diarizer`, `parakeet`, and `plugins` do not construct a
Firestore client.

Production `firestore.Client(` construction is in `backend/database/_client.py`.
There is no `firebase_admin.firestore.client(` and no product `AsyncClient(`.
Operator and emulator scripts that call `firestore.Client(` without importing
`database._client` are not covered. They are not the always-on fleet. Scripts
that import a module which imports `_client` are covered by the class
patch. Scripts that do not, including
`backend/scripts/support/find_stripe_entitlement_mismatches.py` and
`backend/scripts/scan_wake_word_variants.py`, are not.

## Readers this Python probe cannot see

Measure these as the residual: billed reads minus the ledger sum, after the
Python fleet is on this commit. Server SDK traffic is `module="__unknown__"`
in Firestore audit logs, so a module filter does not name them. The daily
workflow does not enable DATA_READ. Turning that audit log on requires
`resourcemanager.projects.setIamPolicy`, which this measurement job does not hold.

| Reader | Path | What it reads | How to measure |
|---|---|---|---|
| `getOrgConversations`, `searchOrgConversations`, `getOrgActionItems`, `modifyActionItem` | not in this repo | org conversation and action-item documents | residual after the Python probe; function instance count in Cloud Monitoring if the function runtime exports one |
| `acceptInvitation`, `inviteUser`, `declineInvitation`, `manageUser`, `cleanupExpiredInvitations` | not in this repo. `web/admin/lib/services/invitation.ts` calls `inviteUser` | invitation and membership documents | same residual. `inviteUser` is a callable, so its reads are not in the admin page's browser SDK |
| `ext-firestore-typesense-conversations-indexonwrite`, `ext-firestore-typesense-conversations-backfill` | Firebase Typesense extension, not in this repo. Still installed; see `backend/utils/conversations/typesense_index.py` | conversation documents on write and backfill | residual. Uninstall is a separate change |
| admin web client | `web/admin/components/auth-provider.tsx` `getDoc` on `adminData/{uid}` | one admin document per signed-in session | Firebase client SDK, not this process. Count it inside the residual, or with a client-side counter that is not in Prometheus today |
| personas web client | `web/personas-open-source/src/lib/firebase.ts` and the `getDocs` / `getDoc` calls under `web/personas-open-source/src/app/` | `plugins_data` and `users` | same. This tree has no `.onSnapshot(` / `.on_snapshot(` call |

Mobile clients in this repo do not use `cloud_firestore`.

## Origin attribution (always on)

`omi_firestore_billed_reads_by_origin_total{origin,collection,kind}` records the
same amount at the same `_record` boundary as `omi_firestore_billed_reads_total`.
Do not add the two counters. No lever controls origin accounting. It performs no
additional Firestore/Redis calls and cannot change a read's result or exception.
The new work per read is bounded dictionary/set lookups and one counter increment;
collection-group aliases are precomputed rather than scanning the allowlist.

`FirestoreTierMiddleware` binds the live ASGI scope for HTTP and WebSocket
requests. Recording lazily reads `scope['route'].path` after Starlette has routed
it: `http:/v1/users/{uid}` or `ws:/v4/listen`. It never labels `scope['path']`.
Before a route is known, the label is `http:unmatched` or `ws:unmatched`. A context
without a request or named task/job is `unset`. Auth/executor copies preserve the
ContextVar through the existing `run_blocking`/`submit_with_context` helpers.
Bare new threads and raw executor submissions require explicit context copying.

```python
from database.firestore_read_origin import read_origin

with read_origin('job:daily_summary'):
    run_daily_summary()

@read_origin('job:x_connector_sync')
async def sync():
    await run_sync()
```

Use source-code constants, never uid/job/session IDs, payload fields or raw URLs.
The context manager also decorates synchronous functions; async decorators cover
the entire awaited invocation. `start_background_task(coro, name='worker')`
automatically sets `task:worker` in the created task's context, leaving its actual
name, coroutine, cancellation and completion callback unchanged. Existing dynamic
task names are normalized to registered families (for example
`sync_pipeline:<job_id>` → `task:sync_pipeline`,
`fair_use_classifier:<uid>:<session_id>` → `task:fair_use_classifier`,
`x_initial_sync_<uid>` → `task:x_initial_sync`). Extend the fixed family registry
when introducing another dynamic task-name format.

Names register only on observation. At most 400 distinct route/job/task origins
are retained per process, plus `unset`, unmatched and `overflow` buckets.
`omi_firestore_origin_label_overflow_total` increments for observations rejected
by the cap. There is no origin × collection × kind pre-initialization. The first
read creates its series. The collection allowlist includes account cutover,
client devices, prompt/usage state, durable queues, daily summaries, dreams,
finalization, sync backfill/content/dead-letter collections and fixed batch
pipeline namespaces; document IDs are removed before matching.

With the existing `FIRESTORE_READ_LEDGER=1`, schema-2 cumulative snapshots also
carry `reads_by_origin`. It uses the same accumulator boundary and project scope
as the old kind/tier fields and resets with them at UTC day rollover. All old
fields and reconciliation semantics remain intact; the existing reducer ignores
this additional field.

After every relevant replica has upgraded, check both counter parity and the
named fraction in the same production scrape scope:

```promql
# Must remain 1 (no double counting or lost origin observations).
sum(increase(omi_firestore_billed_reads_by_origin_total[1h]))
/ sum(increase(omi_firestore_billed_reads_total[1h]))

# Conditional attribution among probe-observed backend reads; target >= .90.
sum(increase(omi_firestore_billed_reads_by_origin_total{origin!~"unset|overflow|http:unmatched|ws:unmatched"}[1h]))
/ sum(increase(omi_firestore_billed_reads_by_origin_total[1h]))

# Rank origins and collections; compare identical windows before/after a lever.
topk(30, sum by (origin, collection) (increase(omi_firestore_billed_reads_by_origin_total[1h])))

sum(increase(omi_firestore_origin_label_overflow_total[1h]))
```

At least two scrapes of a newly created series are needed for `increase()`; its
first observation is not a precreated zero. These checks alone do not establish
that 90% of **billed fleet reads** are named: reconcile coverage against Cloud
Monitoring/billing as above, add the separately logged admin reads, and account
for uninstrumented services and index-entry residuals. No production coverage
claim is justified by unit tests.

## Admin server reads

`web/admin/lib/firebase/admin.ts:getDb()` returns a cached Firestore facade.
It counts document/query/collection-group `get`, `getAll`, transaction reads,
query streams, empty-query floors, offsets and `count()` batches (ceil(count/1000),
minimum 1). Writes use the original SDK objects. SDK internal funnels are not
wrapped, preventing duplicate counting. Snapshot accessors remain synchronous;
returned snapshot refs and query builders retain instrumentation. Arbitrary
sum/avg aggregates retain the one-read minimum estimate. Reads through the default
`admin` export or other SDK instances bypass this facade; callers should use
`getDb()`.

The installed Next 16 runtime's work and request AsyncLocalStorage stores supply
the router-owned template and request identity. One `after()` callback per request
emits one structured `firestore_read_ledger` JSON line, including the precompute
request at `http:/api/internal/precompute`. No route edits are necessary. These
Next internal store imports must be checked when upgrading Next. Non-Next scripts
can use the explicit sync/async boundary:

```typescript
import { withFirestoreReadLedger } from '@/lib/firebase/read-counter';
await withFirestoreReadLedger('job:stats_precompute', () => runPrecompute());
```

Each admin request/run has its own epoch and `seq=1`, with schema 2,
`service=web-admin`, UTC `day`, `lookup`, `not_found`, `query`, `origin`,
`reads_by_origin` and `reads_by_collection`. Final rows may be summed after
deduplicating `(service,epoch,day,seq)`; they are not backend process-cumulative
snapshots. The ledger excludes known non-`based-hardware` projects and marks
unknown SDK project identity with `unscoped=1`, matching Python's conservative
scope rule. The bounded in-process counter snapshot is exported by
`firestoreReadCounts()` (origin × reviewed collection name × kind, plus origin
overflow). Admin collection labels use the final collection name, so collection
group and nested reads can be compared without document IDs.

The Python reconcile tool's shipped-service allowlist currently excludes
`web-admin`; an integrator must explicitly add it before counting these rows in
that tool. Keep Cloud Run logs enabled. A request killed before its `after()`
callback loses that request's ledger; in-process counters are still updated.
Standalone code outside Next must provide an explicit run boundary to emit a row.
Neither implementation adds a fallback database read to recover missing context.

### Integrator entrypoint wiring

Import `read_origin` from `database.firestore_read_origin`. Put each decorator
immediately above the function and below any router decorator. Already launched
named tasks receive `task:` labels automatically; these optional `job:` overrides
make the durable origin independent of the launcher. Do not apply a decorator
and an overlapping context for the same entrypoint.

| Entrypoint | Exact line |
|---|---|
| `main.py:_periodic_deletion_wipe_reconcile` | `@read_origin('job:periodic_deletion_wipe_reconcile')` |
| `main.py:_periodic_listen_finalization_reconcile` | `@read_origin('job:periodic_listen_finalization_reconcile')` |
| `main.py:_drain_pending_deletion_wipes` | `@read_origin('job:startup_deletion_wipe_reconcile')` |
| `main.py:_drain_listen_finalization_jobs` | `@read_origin('job:startup_listen_finalization_reconcile')` |
| `main.py:_drain_stale_processing_conversations` | `@read_origin('job:startup_stale_processing_reconcile')` |
| `main.py:_drain_stale_in_progress_conversations` | `@read_origin('job:startup_stale_in_progress_reconcile')` |
| `main.py:_drain_abandoned_byok_finalization_jobs` | `@read_origin('job:startup_byok_abandonment_reconcile')` |
| S2's `main.py:_run_fsr_loop` (alternative fine-grained override around its existing body; loop names are S2's fixed registry) | `with read_origin(f'job:{loop_name}'):` |
| `modal/job.py:main` (notifications + daily summaries) | `@read_origin('job:notifications')` |
| `modal/x_connector_sync_job.py:main` | `@read_origin('job:x_connector_sync')` |
| `modal/frame_request_retention_job.py:main` | `@read_origin('job:frame_request_retention')` |
| `modal/day3_reengagement_email_job.py:main` | `@read_origin('job:day3_reengagement_email')` |
| `modal/conversation_selfheal_job.py:main` | `@read_origin('job:conversation_selfheal')` |
| `routers/sync.py:sweep_sync_backfill_sequencer` (`/v2/sync-backfill-sequencer/sweep`) | `@read_origin('job:sync_backfill_sequencer')` |
| `routers/dream_sweep.py:canary_dream_agent` (`/v2/dream-agent/canary`) | `@read_origin('job:dream_agent_canary')` |
| `routers/dream_sweep.py:sweep_dream_agent` (`/v2/dream-agent/sweep`) | `@read_origin('job:dream_agent_sweep')` |
| `routers/candidate_integration_sweep.py:sweep_candidate_integrations` (`/v2/candidate-integrations/sweep`) | `@read_origin('job:candidate_integration_sweep')` |

Cron HTTP routes already receive their route-template origins without these
optional job decorators. `main.py` also launches live-STT refresh,
executor health and proactive dispatch with constant names; those receive
`task:live_stt_fleet_health`, `task:executor_health` and
`task:proactive_message_dispatcher` automatically. S2's new startup queue publisher
receives `task:startup_durable_queue_age_publish` automatically.

The other ASGI entrypoints need the same middleware: add
`from database.firestore_tier_context import FirestoreTierMiddleware`, then
`app.add_middleware(FirestoreTierMiddleware)` in `pusher/main.py` after app
construction, in `desktop_backend.py:_build_app`, and in `llm_gateway/main.py`
after app construction. Without those additions their unscoped reads remain
`unset`; `main.py` already installs the middleware. The Scheduler inventory also
contains `/v1/webhooks/sentry/poll`, whose handler is absent from this checkout;
no verified function exists here to decorate. Finops' scheduled job uses BigQuery,
GCS and provider APIs in a standalone image, so importing the backend origin
module into it is unnecessary. `modal/main.py` is the VAD service, not a Firestore
job.
