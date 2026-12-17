# Retire legacy Python Batch coordination

**DO NOT MERGE** the Phase B diff before Release records 24 clean hours after
Phase A, green CI, and panel `SHIP` for the candidate head. Release owns
production writes. Record the rollout in SCA-4373 and the shutdown, rollback,
and merge receipts in SCA-7495.

## Scope and denominator

Original caller inventory snapshot: `origin/main` at `8abca8b9446a`. The existing
`batch-pipeline` admission percentage measures Batch versus the old upload
pipeline. It has a different denominator from Go versus Python within Batch.
Use **Go-accepted eligible new Batch uploads / all eligible new Batch uploads**
with acceptance assigned to the engine holding the durable receipt. Deduplicate
retries by upload identity. Publish offered, refused, retryable, Python and Go
counts separately, plus an exclusion count by lane. A missing or unsuccessful
Go admission must be visible and must not qualify as a transfer. Track old
Python receipts separately until they settle or have a continuing consumer.

Check the [Go session contract](../../../backend-go/internal/session/CONTRACT.md)
and the serving revision. In `backend/config/go_batch.py`,
`session_cohort_contains` covers both step zero and the external cohort.
Verify the effective rollout and compatible engine pin on each route.
`backend/routers/sync.py` and
`backend/utils/batch_pipeline/intake.py` read earlier custody before admitting
new Go work through `go_session_intake.py`. The eligibility receipt must cover
the exact serving route and artifact, not infer an engine from a current owner
pin. The [migration contract](../../../backend-go/docs/batch-migration/README.md)
retains native record, WAL handoff, coalescing, source reuse and BYOK. Include
repairs, late arrivals, held work, and existing status IDs in the custody
receipt, even when they are outside the new-admission denominator.
`backend/config/batch_pipeline_record_wal_handoff.py` owns
`RECORD_WAL_HANDOFF_ENABLED` and `RECORD_WAL_HANDOFF_SETTLE_ENABLED`.
`backend/config/batch_pipeline_source_reuse.py` owns
`BATCH_SOURCE_REUSE_ENABLED`. BYOK remains an eligibility exclusion
(`requires_python_byok` in `backend/database/batch_engine_pin.py`).
An already Go-pinned owner with an unsupported upload can receive a retryable
refusal. Verify that exclusions reach the correct lane before counting them
as served.

## Caller inventory

The Python read probe
(`backend/database/firestore_document_probe.py`) exports
`omi_firestore_billed_reads_by_caller_total{collection,kind,caller,engine,population}`
and `omi_firestore_billed_reads_by_origin_total{origin,collection,kind}`.
The caller column shows query sites, with module paths relative to
`backend/`. The first product frame is used, so cursor reads, transactions,
privacy proofs and join reads have their own callers. Streamed results and
empty-query floors both count. Use production ledger/service labels to
separate Integration, the optional projection pump, and worker deployment.
Python job/task origin is inherited through `run_blocking` and overridden
where a query has its own `read_origin` decorator. Batch worker loops created
with plain asyncio have no task origin and can report `unset`. Caller and
origin are separate metric views of the same reads.
At this snapshot the workload classifier fills `engine` and `population`
for ordinary-sync finalization. Batch sweep attribution needs caller and
service/origin filters even when the workload labels both say `other`.

| Caller and control | Firestore read attribution | Go replacement or retained owner |
| --- | --- | --- |
| `backend/main.py` → `backend/utils/batch_pipeline/serving.py` `supervise → reconcile_async → reconcile → _maintain`; `BATCH_PIPELINE_SERVING_ENABLED`, `BATCH_PIPELINE_SERVING_TICK_SECONDS` | `database.batch_pipeline_store:due`, `ready_owners`, `held_merge_owners` on jobs/owners; `merge_discovery/cursor` point and CAS reads in `utils.batch_pipeline.ready_discovery`; serving origin `task:batch_pipeline_serving` | Retain shared lease recovery, retry, ready result and ordered merge for older Python custody, native record/WAL, coalescing, source reuse and BYOK. For *new Go-admitted* jobs, workerd and Postgres own these responsibilities. |
| `backend/routers/batch_pipeline.py` POST `/v2/batch-pipeline/reconcile` and GET `/v2/batch-pipeline/metrics` | Same store callers as serving; route origins `http:/v2/batch-pipeline/reconcile` and `http:/v2/batch-pipeline/metrics`. Read-only metrics uses the sampler callers below. | Keep the worker-authenticated reconcile route and the shared repairs. Metrics can otherwise enter maintenance with `recover_quarantine=False`. `BATCH_PIPELINE_READ_ONLY_METRICS_ENABLED` or `BATCH_PIPELINE_PROJECTION_PUMP_ENABLED` selects metrics-only mode when a sampler exists. |
| `backend/diarizer/batch_pipeline_runtime.py` → `backend/utils/batch_pipeline/pump.py` `_maintain`; the same maintenance is inherited by `remote_scheduler.py` `MixedSchedulerPump` under `BATCH_PIPELINE_GO_COMPUTE_ENABLED=1` | `database.batch_pipeline_store:due`, `protected_capture_page`, `ready_owners`, `held_merge_owners`; job point reads after the fallback result-ready page, plus lease and cursor transactions. `RecoveryCaller` values in `backend/database/batch_pipeline_recovery_discovery.py` are `pump_recovery`, `serving_maintenance`, and `serving_reconcile` for the gateway metrics. | Keep the Python half of the mixed worker and its producer/heartbeat/report paths. Workerd's compute lease RPCs in `backend-go/cmd/workerd/batch_compute_http.go` and `backend-go/internal/adapters/sessionstore/compute.go` replace these only for Go session work. |
| Queue discovery helpers `backend/utils/batch_pipeline/scheduler.py` `recover`, `ready_discovery.py`; `BATCH_PIPELINE_READY_DISCOVERY_CURSOR_ENABLED`, `BATCH_PIPELINE_READY_DISCOVERY_OWNERS_PER_TICK`, `BATCH_PIPELINE_READY_DISCOVERY_TICK_SECONDS` | Cursor off or failure falls back to `database.batch_pipeline_store:due` for `result_ready`; retry scans remain primary. `backend/database/jobstore/index_store.py` may use Postgres hints for `due_leased`, with Firestore safety scans, fallback and game-day rechecks. | Retain. The hint index is for the Python queue. It is distinct from Go session custody and keeps its primary verification and fallback reads. |
| `backend/utils/batch_pipeline/serving.py` `reconcile → Projector.sweep` and `projection_pump → Projector.sweep` in `backend/utils/batch_pipeline/projection.py` | `database.batch_pipeline_store:projection_page` and projection point/transaction callers; origins `task:batch_pipeline_serving`, `task:batch_projection_pump`, or reconcile/metrics HTTP. Finish reads include separate `projection_finish_page.py`/follow-up paths. | Keep Integration's `BATCH_PIPELINE_SERVING_PROJECTION_SWEEP` enabled. `BATCH_PIPELINE_PROJECTION_PUMP_ENABLED` and its cadence/page settings control the separate, currently declared dark pump. Go session publication is in `backend-go/cmd/workerd/session_runtime.go` and `backend-go/internal/adapters/sessionstore/publication.go`. Actively published Python rows still rely on this sweep. |
| Projection successors, finish and outbox under `backend/utils/batch_pipeline/serving.py` `_supervise_followup_recent`, `supervise_projection_outbox`, owner reconcile and `backend/utils/batch_pipeline/projection_drain.py`; `BATCH_PROJECTION_OUTBOX`, `BATCH_PIPELINE_SWEEP_OWNER_CHAIN_ENABLED`, `batch_followup_recent_read` reliability rule | `database.batch_pipeline_store:projection_page`, `projection_outbox_page`, `projection_successor` and follow-up document/transaction callers. Commit and targeted wakes have their own task or HTTP origins. | Keep the Python ordered continuation, durable outbox and repair path. Go publication/summary uses Postgres `PublicationTargets`/`SummaryTargets`; it cannot drain the Python outbox. |
| Quarantine document walk under periodic inline `Serving._maintain`, `Serving.dispatch_recovery`, and explicit reconcile; fresh-window loop under `Serving.dispatch_fresh_recovery`. Both periodic callers reach the same `backend/utils/batch_pipeline/quarantine_recovery.py` `QuarantineRecovery.sweep` with the same durable cursor. `BATCH_PIPELINE_RECOVERY_DISPATCH_INTERVAL_SECONDS`, `BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE`, `BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS`, `BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS`, `BATCH_PIPELINE_RECOVERY_TASKS_ENABLED`. | `database.batch_pipeline_quarantine_recovery:recovery_candidates` and `fresh_recovery_candidates`. Explicit discovery origins `job:batch_pipeline_quarantine_recovery:recovery_candidates` and `job:batch_pipeline_quarantine_recovery:fresh_recovery_candidates` cover the indexed reads; they combine the inline and dedicated sources. Lease, cursor and stage-policy reads are additional. | Retain the dedicated document-order and fresh-window paths and the manual route. **Stage removal of the duplicate inline caller only while the dedicated dispatcher runs.** Go session vendor/GPU retries and authorized expiry live on workerd for Go work. They do not consume old Python quarantine. |
| `backend/utils/batch_pipeline/serving.py` `_supervise_held_dead_letters`, `_maintain` → `sweep_held`, `release_held_scan`, `ProjectionHeldDeadLetter.tick`, and `backend/utils/batch_pipeline/parked_sweep.py`. `BATCH_HELD_DEAD_LETTER_ENABLED`, `BATCH_INPUT_EXPIRING_ENABLED`, `BATCH_PIPELINE_HELD_PARTIAL_ENABLED`, projection hold policy, `BATCH_PARKED_JOB_SWEEPER_ENABLED` | `database.batch_pipeline_quarantine_recovery:held_candidates`, `input_expiring_candidates`, `dead_held_candidates`, `backend/database/batch_pipeline_projection_hold.py` expiry queries, and `job:batch_pipeline_parked_sweep` | Keep late-input, allowance, expired leases, partial projection and explicit repair obligations for Python jobs. Go compute expiry and purge are scoped to Go custody. |
| `backend/utils/batch_pipeline/serving.py` `tick_allowance_holds`, `refresh_fresh_guard`, `_supervise_backlog_heartbeat` plus worker and metrics sampling; `BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED`, `BATCH_ALLOWANCE_IDLE_PROMOTE_ENABLED`, queue sampling levers in `backend/config/firestore_read_levers.py` | `job:batch_allowance_hold:tick`, `job:batch_pipeline_store:timeliness_sample`, store `ready_for_capacity`, `oldest`, and the guarded lease/owner reads in `backend/utils/batch_pipeline/backlog_heartbeat.py` and `idle_promote.py` | Retain Python entitlement, backlog safety and visibility. Go's own condition/expiry receipts don't certify Python holds or scheduler health. |
| `backend/utils/batch_pipeline/serving.py` `drain → live.drain_recordings`; `backend/scripts/record_seal_sweep.py` → `backend/utils/batch_pipeline/record_seal_sweeper.py`; record-seal workers and fenced repairs; `RECORD_SEAL_SWEEPER_ENABLED`, `RECORD_SEAL_SWEEPER_MODE` and policy in `backend/config/record_drain.py` | `database.batch_pipeline_store:due` for `record_pending` and native record lease-recovery queries, explicit `job:record_seal_cluster_repair:discover_jobs` where used, plus record-owned receipt reads | Retain native record, live Listen, and WAL handoff. The Go session intake does not take over these workers. |
| `backend/utils/batch_pipeline/serving.py` `drain_upload_holds → upload_coalescing.drain`; `BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED` controls production of new holds | `database.batch_pipeline_coalescing:due`, group/quota/CAS and scanner lease reads | Keep consuming old coalesced holds even when new holds are disabled. |
| `backend/utils/batch_pipeline/serving.py` `_maintain → database.batch_pipeline_staging.reap` and `retention.cleanup_completed_artifacts`; privacy maintenance started by `backend/main.py` | `database.batch_pipeline_staging:unsettled`, `utils.batch_pipeline.retention:cleanup_completed_artifacts`, and purge/late-sweep query callers in `backend/database/batch_privacy_late_sweeps.py` | Retain Python artifact cleanup, held and preexisting erasure. Go has `privacy_purge`/`privacy_refresh` in workerd, `backend-go/internal/adapters/sessionprivacy`, and a Go session-staging lifecycle. User-document privacy checks remain budgeted effects. |
| `backend/utils/batch_pipeline/pump.py` → `shadow_worker.ShadowRunner.maintain` → `backend/database/batch_pipeline_shadow.py` `reap`; `BATCH_PIPELINE_SHADOW_PERCENT` controls shadow admission | `database.batch_pipeline_shadow:stale_jobs`, job and shadow-control transaction reads | Retain the Python shadow custody/expiry while opted in and until its own stock has settled. This is separate from Go session serving. |
| `backend/routers/enrichment.py` POST `/v2/enrichment/sweep` → `backend/database/outbox_provider_stt.py` `sweep`, `sweep_running`, `sweep_held`. Enrichment maintenance and `backend/routers/batch_provider_stt.py` also call `backend/utils/batch_pipeline/overflow_pump.py` after provider deliveries. `BATCH_VENDOR_HELD_REDRIVE_ENABLED`, `BATCH_VENDOR_OVERFLOW_ENABLED`, `BATCH_VENDOR_OVERFLOW_ENTER_SECONDS`. | `database.outbox_provider_stt:sweep`, `sweep_running`, `sweep_held`, and `database.batch_pipeline_store:aged_ready` for the overflow page. HTTP origins `http:/v2/enrichment/sweep` and `http:/v2/batch-pipeline/provider-stt/run`. | Keep provider lost-wake, running and held recovery, and GPU overflow for Python receipts. The workerd vendor pass only advances Go sessions. |
| `Serving._maintain → reprocess.sweep → backend/utils/enrichment/outbox.py`; maintenance endpoints in `backend/routers/enrichment.py` and `backend/routers/sync.py`; summary debt and v3 finalization paths started by `backend/main.py` | `utils.enrichment.outbox:due_snapshots`, enrichment cursor/CAS and summary-debt/conversation readers. Background origin is `task:batch_pipeline_serving` for the call embedded in serving. | Retain v3, live Listen and enrichment on Python. The Go summary producer in `backend-go/internal/adapters/batchfollow` delivers through the configured enrichment handler, so the Python consumer still matters. |

Workerd's `sessionRuntime.run` schedules the Postgres vendor, compute-expiry,
publication and summary passes. Its
`omi_session_firestore_operations_total{path,operation}` counts **attempted
document operations instrumented by the session writer**. Use the Firestore
billing/coverage ledger and the replay budget for total verification. Do not
treat that counter as a full billed-read inventory or add it to the Python
caller and origin views. `GO_BATCH_SESSION_SUMMARY_{QUEUE,HANDLER,INVOKER}`
wires summary dispatch. The Go side's storage and auth gates are
`GO_BATCH_SESSION_BUCKET`, `GO_BATCH_SESSION_NAMESPACE`, the edge key, and the
compute and privacy OIDC bindings in `backend-go/cmd/workerd/session_runtime.go`.

## Phase A — reversible shutoff

Release must first admit the standalone Phase A PR through the protected
source path. It preserves existing behavior by default. This Phase B draft
removes the switch and cannot be used to stage Phase A.

1. Follow SCA-4373 and SCA-7495. Restore strata after rollback. Require clean
   unit floors of 5 David-only, 50 at 1%, 250 at 10% and 1,000 at 50% before
   advancing to 100%. At verified 100%, check matched Go/Python intake and
   session errors, Firestore reads and writes per unit and p50/p90 latency
   against the pinned SLOs. Verify automatic rollback, fenced handback,
   zero residual legacy work for the retiring path and continuing consumers
   for retained lanes. Hold if any evidence is missing or stale.
2. Record the currently receiving revisions, settings, source SHA and image
   digests. Baseline Python lease/retry and ready stocks, unpublished results,
   projection and quarantine ages, recovery deliveries, v3/Listen completion,
   and Firestore reads/writes per input and per hour. Verify successful
   dedicated quarantine passes on Integration and a positive
   `BATCH_PIPELINE_RECOVERY_DISPATCH_INTERVAL_SECONDS` (default 5).
3. Set `BATCH_PIPELINE_INLINE_QUARANTINE_SWEEP_ENABLED=false` on Integration
   via the protected service config path. If using the
   [Config Train](../../../.github/workflows/config_train.yml), plan from the
   reviewed main ref and apply that ref. Carry the setting in the deploy
   overlay so a subsequent deploy preserves the intent. The switch gates the
   scheduled inline walk only. A zero or off dispatcher interval retains the
   inline fallback, and explicit reconcile stays available.
   The inline serving pass and dedicated dispatcher elect on different
   leases. Check progress and lease turnover for the dedicated route under
   load as well as checking its configured interval.
4. Verify the flag and traffic on the receiving revision. Account for tagged
   or minimum-instance revisions that might still scan. Compare quarantine
   candidate read rates and recovery delivery/age against baseline. The
   existing candidate metrics aggregate both scan entrances, so confirm
   attribution with the serving SHA/flag and the dedicated dispatcher outcome.
   Start the 24-hour window at the verified shutoff time.

On a guard trip, growing or unknown custody stock, missing observations, or
recovery throughput loss, restore the temporary flag to explicit `true` or
restore the verified pre-change revision/settings. Restore the source
declaration too. Removing an ops-file key alone leaves an existing env value.
Confirm the older behavior and recovery progress. Keep Go handback under its
[engine pin custody protocol](../../../backend-go/internal/session/CONTRACT.md).

## Phase B — deletion and readback

The deletion makes dedicated quarantine dispatch the only scheduled document
walk when its interval is positive and removes the temporary Phase A key.
The zero-interval inline fallback remains for existing supported operator
settings, and worker-authenticated explicit reconcile remains for repair.
Restore the Phase A image and setting to recover dual periodic dispatch
after Phase B if needed. The shared sweep queries have no durable per-lane
filter. This change leaves their Python producers and consumers in service.
A wider retirement needs a migration or partition that attributes historical
rows as well as new admission, with query-time exclusion and no per-row pin
lookups.

Require 24 continuous clean hours from the verified shutoff, green CI and
`omi-panel review` `SHIP` on the actual deletion head. Admit that head through
the merge queue with an exact match during 09:00–21:00
`America/New_York`. Keep the
last working image and settings through settled readback.

Post a `READBACK:` with matched time windows and sources:

- **Firestore** — billed reads and writes, per admitted unit and per hour.
  Include quarantine candidate reads, other legacy origins, Go document
  effects, collection totals, and outstanding states. Record query floors,
  service/revision counts and population exclusions with the deltas.
- **Cloud Run** — serving revisions, source SHAs/digests, traffic, effective
  flags, instance-seconds, request/error rates and any worker revision or
  replica changes. Cover every receiving revision.
- **Product** — input and completion counts, queue/held and follow-up ages,
  capture-to-episode p50/p90, stuck Home rows and gross guard results. Record
  the actual shutoff and merge times. A missing or stale series is unknown.
