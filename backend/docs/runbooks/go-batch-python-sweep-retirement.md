# Retire legacy Python Batch coordination

Release owns the production writes and merge. Record the rollout evidence in
SCA-4373 and each shutdown, rollback, or merge receipt in SCA-7495.

## Confirm the scope before starting the clock

The [Go migration contract](../../../backend-go/docs/batch-migration/README.md)
covers ordinary staged sync in the first serving cut. It lists native record,
WAL handoff, coalescing, source reuse, and BYOK as Python paths. The rollout
receipt must identify the denominator for 100% and account for each path that
still writes Python coordination rows. For each such path, show its replacement
or leave its producer and consumer running. Count late arrivals and retries
against the same scope.

| Coordination path | Current control and dependency |
| --- | --- |
| Integration's global projection sweep in `Serving.reconcile` | `BATCH_PIPELINE_SERVING_PROJECTION_SWEEP=off` skips `Projector.sweep`, including on request-triggered reconcile. Owner wakes, held drains, metrics, and leader maintenance continue. The November 22 attempt to move this work to the dedicated pump [lost completion throughput and was reverted](../listen_pusher_pipeline/changes/2026-11-19-projection-pump-deploy-target.md#ramp-plan). |
| Dedicated Cloud Run projection pump | Verify `BATCH_PIPELINE_PROJECTION_PUMP_ENABLED=false` on the serving revision. Its loop ignores the Integration switch. Leave the `projection_pump` process role in place. |
| Serving maintenance and the GKE Batch worker | `Serving._maintain` and `Pump._maintain` still recover leases and discover ready Python results. The Integration projection switch leaves both paths running. The ready-discovery cursor flag falls back to the oldest-row scan. Confirm an independent replacement and a tested inverse before including either path in a shutoff. |

For the full deletion PR, show which endpoint or worker picks up each remaining
obligation, including on a restart or lost wake. Take a read-only baseline of
active leases, queued and result-ready rows, unpublished results, and pending
projection follow-ups. Reconcile held, deferred, and cleanup work to its
continuing owner under the [queue safety contract](batch-queue-safety.md).
Keep old status IDs, privacy/erasure obligations, and existing custody records
readable while they still have callers.

## Phase A — reversible shutoff

1. Start the 12-hour window at the verified time Go reached 100% of the agreed
   scope. Require 12 continuous clean hours and zero guard trips. Wait until
   09:00–21:00 in `America/New_York` to apply. A guard trip restarts the clean
   interval. Require fresh observations through the actual apply time.
2. Capture the current Cloud Run receiving revisions, traffic and settings,
   the deploy source SHA and image digests, and any worker revision, replica
   floor and active flags in scope. Record the inverse with the same targets
   before apply. Confirm that no Python path in scope still needs the sweep to
   publish or settle work.
3. For the Integration projection sweep, stage a reviewed change to
   `cloud_run.backend-integration.env.BATCH_PIPELINE_SERVING_PROJECTION_SWEEP`
   with the literal value `'off'` in `backend/deploy/ops/prod.yaml`. Align the
   deploy overlay so a later deploy carries the same intent. Use the
   [Config Train](../../../.github/workflows/config_train.yml) with
   `environment=prod`, `mode=plan`, and the admitted source ref on main. Apply
   the reviewed plan using the same ref when Release has verified the gate.
   This operation shuts off the Integration projection sweep. Only include
   the serving and worker queue sweeps after their own replacements and
   reversible controls have been verified.
4. Verify the effective switch and receiving traffic on the new revision.
   Check that old revisions can no longer run the sweep, including any tagged
   or minimum-instance revisions. Compare fresh caller-specific sweep metrics
   and the custody census to the baseline. Start the 24-hour clock at the
   verified shutoff time for the **entire** agreed deletion scope.

On a guard trip, growing backlog, missing custody evidence, or a blind
measurement, stop the clock and restore the verified prior settings through
Release. For Integration, explicitly restore the recorded enabled value
(typically `'true'`) and align both source files. An ops-file entry removal
alone doesn't reset an environment variable already on the service. Verify
receiving traffic, sweep activity, and that the outstanding queue is draining.
Any Go-to-Python handback must also follow the
[engine pin custody protocol](../../../backend-go/internal/session/CONTRACT.md).

## Phase B — merge and settled readback

After another 24 continuous clean hours with the retired sweeps off, merge
during the same Eastern window. Require green CI and an `omi-panel review`
`SHIP` verdict for the deletion PR head being admitted. Use the repository
merge queue with an exact head match. If the head or the release evidence
changes, recheck the merge gate. Retain the previous deployable image/config
through the settled readback so Release can restore the swept paths by
restoring both code and settings.

Post a `READBACK:` with the evidence time ranges and links:

- **Firestore** — matched pre-shutoff and settled intervals with billed
  reads and writes per input unit and per hour. Include legacy sweep origins,
  Go-side user-document effects, total operation counts, and the outstanding
  custody counts by state. Use the same windows and unit populations when
  calculating deltas.
- **Cloud Run** — serving service, revision, source SHA, digest, traffic split,
  effective flags and instance counts. Include request/error rates,
  instance-seconds, and the corresponding window and baseline. Record the
  worker revision and replicas if changed. Evidence must cover all receiving
  revisions.
- **Product and guards** — admitted units, published completions, queue and
  follow-up age, capture-to-episode p50/p90, stuck Home rows, and guard
  observations for both windows. Record the actual shutdown and merge times.
  A missing or stale series is an unknown result.
