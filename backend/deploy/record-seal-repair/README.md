# Independent in-cluster seal repair

The CronJob is retained **suspended by default** for rollback. The continuous CPU
path and evening overlap procedure are in
[`record-seal-workers.md`](../../docs/runbooks/record-seal-workers.md).

Owner: two-lane lead. Deploy only through the approved worker release train.
The host-side repair loop remains an operator fallback. This job reuses the
worker image, KSA/GSA and encryption-secret reference. It runs on CPU nodes,
independently of the unchanged 240-second sweeper. No GPU is allocated.

When unsuspended: 8 disposable row processes per pod (live and pinned production values),
270 seconds per row (configurable1–270), 1500 seconds per cycle, and a1680-second
Kubernetes Job ceiling. Schedule: every minute after the first-shipment patch;
every five minutes before it, with `concurrencyPolicy: Forbid`. Rows that exhaust a budget are counted
and skipped; all other rows continue. A timed-out transaction might have
committed: the next canonical plan reconciles the row instead of blindly
replaying a write. The controller kills/reaps each row's process group, including
decoder descendants, even when the row leader already exited and on TERM.

Discovery pages completed `batch_live_v1` / `batch_sync_v1` metadata by
`finished_at, __name__` descending (newest first) within each pass, skipping already-closed rows, with hard caps
of 10,000 metadata reads / 1024 unsealed candidates and 60 seconds. The added
collection-group composite index must be READY before deployment. Discovery
reads only finish/closed metadata. Lead ruling `f79d45` authorizes a maintenance
read/write per apply cycle; ruling `4cbd2a` extends this to two encrypted
point writes on the same document and key at
`batch_pipeline_prod_maintenance/record_seal_repair_cursor_v2_<shards>_<index>` (each cursor carries the
shard-count suffix, one pod included, so a shard-count change starts fresh passes). The cursor's
finish time and private path are authenticated/encrypted with a domain-separated
key derived from the existing job encryption secret; no plaintext identities or
cursor payloads are logged. Firestore nanoseconds round-trip without truncation.
It advances **before** slow work and wraps at the end of the pass, so a refused
prefix or closed-row scan cap cannot monopolize every run. Interrupted/deferred
rows are revisited. The initial checkpoint covers the first worker group. After the cycle, a
second checkpoint advances past the last row actually attempted, including
refusals, exhausted budgets and launch failures, but never past deferred rows.
The first checkpoint survives interruption; the next completed pass wraps to
revisit interrupted and oldest rows. No per-row retry state is persisted. `mode=plan` reads but never advances state.
No new IAM, secret or index is required for the maintenance point read/write.
Each pass freezes its upper `finished_at` boundary in that encrypted cursor;
newer inflow waits for the next pass, so it cannot prevent wrapping back to the
oldest refusals. Existing cursors without a boundary start one on their next
read. The discovery query uses the same finish/name index.
Both absent and explicit-false seals are discovered. Each row gets a fresh,
complete, TLS-verified in-cluster pusher PodList, then canonical singleton
`plan_backfill/apply_backfill` (no job) or `plan_seals/apply_seals` (canonical
record job). Apply authority and transaction checks remain unchanged. Before the full
retained-object walk, repair checks the final chunk with the same tail
predicate and a conservative sample-rounding allowance. A clearly short tail
refuses early; an eligible or rounding-ambiguous row still gets the complete
existing overlap, decoding, checksum, unit-budget and frozen/current finish
proof. Metadata loading reuses the reader's generation-pinned GET.

Unknown/refused/failed rows never grant write authority. PodList continuation,
missing inventory, stale proof after tail download, privacy changes, bare/live
producer tokens and upload failures remain refusals. Sync-owned rows without a
canonical record job are refused by the existing no-job planner. No seal rules,
privacy defaults, audio deletion or notification paths change.

These caps do not prove the 30-minute SLO: long/failed proofs, live producers,
refused privacy or an over-budget backlog can still leave old rows. Lead must
measure actual in-cluster plan/apply throughput and the full age census before
the batch ramp. `discovery_saturated`, `deferred`, `budget_exhausted` and error
counts must be investigated. Cursor fairness avoids permanent prefix starvation;
newest-first priority within a pass is still no guarantee of settlement.

## Deploy and refresh policy without restarting workers

Lead rulings `d1dabd` / `9c0230` require explicit serving-role flags in
`recordSealRepair.serverFlags`. An absent/invalid map refuses before cloud
access; laptop ambient flags are never used. Use the existing operator flag
collector against **all positive-traffic serving revisions**, require agreement,
and copy only its admission-policy allowlist into a private Helm values file:

```yaml
recordSealRepair:
  serverFlags:
    K_SERVICE: backend
    BATCH_PIPELINE_ENABLED: "true"
    BATCH_PIPELINE_PERCENT: "0"
    BATCH_PIPELINE_LIVE_ADMISSION_ENABLED: "true"
    BATCH_LIVE_STT_RETIRE_PERCENT: "0"
    # Also preserve the collected final-pass policy inputs and cohort allowlists.
```

This is a shape example, not current production flags. The stock-drain packet
procedure in backend/docs/listen_pusher_pipeline/changes/2026-11-15-sharded-seal-stock-drain.md
**preserves the live environment and does not refresh RECORD_SEAL_REPAIR_SERVER_FLAGS**.
It deliberately ignores a newly rendered policy map. Do not use it for ramp or
final-pass policy refreshes. A separate target-only, UID/resourceVersion-guarded
policy-map refresh procedure is future work and is not part of this change.
Existing Jobs retain their startup map for up to1680s; new stock-drain Jobs use
the same preserved map. No full worker-chart apply or GPU rollout is permitted.

When live `_ramp` values override revision env defaults, use those effective
percentages in the repair map. Copying only revision env fallbacks is stale.

`register_recording` forces batch/live admission enabled for an already-owned
capture. Tests prove registration succeeds at both 0% and 100%; however its
immutable job policy records different `batch_percent`, `retire_percent`,
`live_stt_retired` and `policy_id`. During the minutes between a rung and the
refresh (or while the previous Job finishes), repaired registrations can freeze
the earlier values. Until the separate policy-refresh procedure exists and is executed, that drift
extends to new stock-drain Jobs too. A policy refresh would prevent it; it
does not rewrite already-created policies. Final-pass inputs must also match
the serving role. Existing pending jobs retain their original admission policy.

## RBAC, metrics and rollback

Both jobs share the existing namespace-only `record-seal-sweeper` Role/Binding:
**pods:list only** for the worker KSA, retained if either job is enabled. No new
IAM/GSA permission is added. Lead must verify the deployer can bind that exact
permission before Helm applies (the existing ci-deployer pods:list grant may
already cover it). No workload YAML/env or PodList is logged or stored.

Counts-only structured JSON rows (`record_seal_repair_row`) contain a closed
disposition, count=1, and seal age in seconds (zero for refusals). Invalid-clock
rows omit seal age and are excluded from both summary age maxima;
`invalid_clock_rows` counts those attempted rows without changing repair eligibility. Proof
refusals also carry a closed `proof_reason`: `tail_lagging`,
`tail_lost_or_unproven`, `overlap_conflict`, `decode_or_checksum`, `budget_limit`,
`finish_missing`, `registration_refused`, or `other`. Tail lagging is a
necessary-condition failure, not proof that an upload will recover or is lost.
No terminal marker or age-gate exemption is written. Summaries
include dispositions, observed oldest age, invalid-clock attempts, saturation and deferred rows. Native
SDK stdout/stderr is suppressed; IDs, exceptions, paths and plan digests are
never output. `log-metrics.json` defines rows by disposition and seal-age
distribution and proof-reason counts; lead installs these metrics through the normal monitoring path.
Metric filters/labels are allowlisted and fixture-tested against private tokens.
Apply and check them with `backend/scripts/messaging_operations.py
record-seal-repair-log-metrics`. Logging accepts a value extractor only on a
DISTRIBUTION, so the five per-row counters carry none (each row line counts 1)
and `omi_record_seal_repair_invalid_clock_rows` is a DELTA distribution of the
per-run count: query its `_sum`.

Rollback: set `recordSealRepair.runtimeEnabled=false` (registered env kill
switch `RECORD_SEAL_REPAIR_ENABLED=false`), or remove only this job with
`recordSealRepair.enabled=false`. Active Jobs retain their initial settings;
lead stops the active repair Job for immediate cessation. `mode=plan` retains
proof reads but performs no writes. The sweeper and host fallback remain usable.

## Aged pending discovery and proof-gated exits

`RECORD_SEAL_REPAIR_JOBS` defaults on; only `off` disables the added discovery
leg. With `RECORD_SEAL_REPAIR_AGE_ORDER` on (the default), it first scans up to
128 pending jobs in the final 24 hours of their stored
`record_dead_letter_deadline_at`, in deadline/name ascending order. It then
fills remaining job places from up to 128 pending jobs in enqueue/name descending
order (newest first). Both select jobs aged at least the existing 30-minute
partial wait. Enqueue age never fabricates a deadline. The required deadline
and recency composite indexes must be READY before image deployment; the
`gcp_diarizer.yml` batch-pipeline-worker path runs the shared readiness gate.
A missing/building urgent index skips only the urgent leg and emits a
content-free `record_seal_repair_urgent` / `index_unavailable` event; ordinary
and conversation discovery continue. Ordinary recency discovery falls back to
hash order if its index is unavailable. Setting `RECORD_SEAL_REPAIR_AGE_ORDER=off`
skips urgency and restores the original document-order jobs query.

The jobs frontiers are encrypted maintenance documents at
`batch_pipeline_prod_maintenance/record_seal_repair_jobs_cursor_v2` (recency)
and `batch_pipeline_prod_maintenance/record_seal_repair_urgent_cursor_v1`
(deadline). The urgent cursor's `enqueued_at` payload slot carries the raw ordered deadline
value as an encrypted scalar scan position, including skipped malformed clocks.
Eligibility still requires a finite positive stored deadline. The query's
`> 0` floor excludes non-positive deadlines; local rejection advances past
any malformed returned row and adds it to `invalid_clock_rows`. A saturated
malformed page therefore cannot pin valid work behind it. The same existing
state/deadline/name index serves both range bounds. Recency
freezes an enqueue horizon; urgency recomputes its window on each run. Old v1
recency/conversation documents remain for code rollback and are not advanced.

Urgent and ordinary jobs together occupy at most half the first worker group
(one for a single-worker run); conversations keep their existing reservation.
Ordinary discovery runs every enabled run within the shared discovery budget.
For job allocation `A = max(1, workers // 2)`, it reserves `max(1, A // 4)`
places when candidates exist; urgency gets the rest, including unused ordinary
reserve. With 16 workers, ordinary work retains 2 of the 8 job places under
continuous urgency; an empty ordinary pass allows 8 urgent jobs. Urgent jobs
still run in deadline order before ordinary attempts. Unused urgent places
return to ordinary candidates without advancing past held ordinary work.
This is a one-run discovery starvation bound, not a settlement-time guarantee;
see the [priority change note](../../docs/listen_pusher_pipeline/changes/2026-11-10-record-seal-priority.md).
All three legs share the existing discovery deadline, aggregate scan cap, row
cap, worker cap and run deadline. Preview writes none of the three frontiers.
Resolution happens inside the existing disposable row budget.

Producer-token, upload-failed and closed-but-pending rows run the existing
same-digest planner/apply path. Closed rows must pass the full retained-tail proof
against both current and frozen finish times; their job state is never advanced
by repair. Admission remains the owner of that transition. Discovery includes
conversations that never completed, but `not_completed` remains a refusal:
repair does not assume finalization authority from age or producer absence.

A valid partial barrier is re-attemptable after the existing one-hour inventory
poll interval, measured from its last repair or initial partial finish. Fresh
producer and transactional privacy proof is required by `finish_partial`; the
barrier and its generations remain intact, and no complete seal is written.
Aged retired coordinators may also reopen through this same fresh-proof transaction.

After seven days (seven existing inventory-idle windows), a missing conversation
may terminally cancel its canonical pending job. A single transaction rechecks
absence, identity, numeric age and privacy. Like `cancel_fenced_recovery`, a
privacy refusal permits only revocation of work; erasure owns all content and
artifact deletion. Cancellation writes no speech receipt, TTL or conversation.

Row events include a closed `blocker` and `disposition`; the aggregate
`blocker_outcomes` counts their combinations. `log-metrics.json` registers
`omi_record_seal_repair_blocker_outcomes` for the Kubernetes CronJob. This repair
is not served on Cloud Run; the `omi_.*` GMP keep list also covers the metric
name. Set `recordSealRepair.jobsDiscovery=off` to pass `RECORD_SEAL_REPAIR_JOBS=off`
to the CronJob and restore the prior discovery and partial-retry behavior. Existing
custody owners stay unchanged.


The November 15 stock drain adds independent hash partitions, continuous fresh
priority and newest-first refills. Production placement/resources, the separate
repair image pin, read/capacity estimates and exact target-only patch/rollback
commands are in [the stock-drain change note](../../docs/listen_pusher_pipeline/changes/2026-11-15-sharded-seal-stock-drain.md).

## Temporary playback projection repair

The production batch worker chart schedules the projection consumer and its
depth census separately from seal repair. Enable the one-off terminal-marker
sweep with `recordProjectionRebuild.sweepEnabled` after the consumer is serving.
It walks a fixed cohort by marker ID and ends when it reaches the end of the
range. `PUSHER_PROJECTION_DEBT_DURABLE_ENABLED=false` stops projection job work.
Set `recordProjectionRebuild.enabled=false` to remove the standalone jobs and
their scrape target when the queue retires.

## SCA-6848 jobs-only projection cutover

The release operator uses the pinned chart as a renderer. This packet creates
only `record-projection-consume`, `record-projection-census`, and their
`record-projection-rebuild` PodMonitoring. It patches the existing
`record-seal-repair` CronJob in place, taking its new image and standalone flag
from the chart while preserving its live job policy. The C2 sweep stays disabled.
This route leaves the worker Helm revision and its GPU HPA, primary, fallback,
seal-worker and seal-sweeper specs outside the write set. Serialize under the
production batch-pipeline-worker release lock. The standard full-chart route
requires separate reconciliation before it can take over these resources.

Use `prod-omi-backend` on the production GKE context. Verify the HPA is 6–12,
the four protected workload specs match intake, and the three new names and
the C2 sweep CronJob are absent. Resolve both explicit `repository@sha256:…`
bindings from the release receipts. The repair image must contain the
`RECORD_PROJECTION_STANDALONE` handoff. The projection image must contain the
consumer and census entrypoint. Confirm eligibility, index readiness, holds
and leases through the release gate. Keep the packet private because it carries
the live repair policy.

```bash
set -euo pipefail
umask 077
stage=$(mktemp -d)
ns=prod-omi-backend
tool=backend/deploy/record-seal-repair/render_projection_cutover.py
packet="$stage/packet"
kubectl -n "$ns" get cronjob record-seal-repair -o json > "$stage/intake.json"
python3 "$tool" prepare --intake "$stage/intake.json" --repair-image "$repair_image" \
  --projection-image "$projection_image" --out "$packet"

kubectl -n "$ns" patch cronjob record-seal-repair --type=json \
  --patch-file "$packet/repair-forward.json" --dry-run=server -o json > "$stage/forward-admitted.json"
jq -e --slurpfile receipt "$packet/receipt.json" '.spec == $receipt[0].after' "$stage/forward-admitted.json"
kubectl -n "$ns" patch cronjob record-seal-repair --type=json \
  --patch-file "$packet/repair-roundtrip.json" --dry-run=server -o json > "$stage/restore-admitted.json"
jq -e --slurpfile receipt "$packet/receipt.json" '.spec == $receipt[0].before' "$stage/restore-admitted.json"

for name in record-projection-rebuild record-projection-census record-projection-consume; do
  kubectl -n "$ns" create -f "$packet/$name.json" --dry-run=server -o name
done
```

The round trip tests restoring the entire intake repair spec on the API server
in one request. The exact delete requests below need existing object identities.
Rehearse those requests against matching disposable resources in a rehearsal
environment before approval. A create dry-run alone does not test deletion.

After approval, create the PodMonitoring and both CronJobs from the packet,
using `kubectl create` so a name collision fails. Apply the guarded repair
forward patch only after all three creates succeed. Record which creates
succeeded. Existing repair Jobs keep their original spec and may finish their
inline prepass. Wait for those Jobs to finish before attributing a scheduled
pass to the standalone consumer. Compare the protected workloads to intake and
retain the receipt until the rollback window closes.

### Exact inverse

Prepare the inverse for the new objects that were actually created, with fresh
GETs. Delete the consumer and census first using foreground propagation and
wait until their Jobs and Pods are gone. Then delete their PodMonitoring.
The rollback generator checks the packet marker and emits UID and
resourceVersion preconditions. If a delete races with a status update, re-read
the same object and regenerate its DeleteOptions. Stop on a marker mismatch.

Use the following helper in the disposable rehearsal shell, with the
rehearsal packet and scratch directory from preparation.

```bash
prepare_projection_delete() {
  local kind=$1 name=$2
  kubectl -n "$ns" get "$kind" "$name" -o json > "$stage/current.json" || return
  python3 "$tool" rollback --receipt "$packet/receipt.json" --current "$stage/current.json" \
    --out "$packet/delete-$name.json"
}
```

For rehearsal, run this block only on the isolated disposable API server.
Use a bare URI and put the dry-run directive in the DeleteOptions body.
Verify that each fixture still has the same UID and resourceVersion and has
no deletion timestamp or foreground-deletion finalizer.

```bash
for target in \
  'cronjob record-projection-consume /apis/batch/v1' \
  'cronjob record-projection-census /apis/batch/v1' \
  'podmonitoring record-projection-rebuild /apis/monitoring.googleapis.com/v1'; do
  read -r kind name api <<< "$target"
  prepare_projection_delete "$kind" "$name"
  uri="$api/namespaces/$ns/${kind}s/$name"
  jq '.dryRun = ["All"]' "$packet/delete-$name.json" > "$packet/rehearse-delete-$name.json"
  kubectl delete --raw "$uri" -f "$packet/rehearse-delete-$name.json"
done
```

For an approved rollback, start a fresh Bash shell at the repository root.
Enter the absolute path to the original cutover packet and the context named
in the rollback authorization. Run the entire block in that shell. For a
partially applied cutover, omit entries for resources that were never created.
Each DELETE uses fresh guarded options written to a new private scratch
directory. A failed GET, generation, DELETE, or wait exits the rollback shell
before it touches any later target.

```bash
set -euo pipefail
umask 077
ns=prod-omi-backend
tool=backend/deploy/record-seal-repair/render_projection_cutover.py
read -r -p 'Original cutover packet directory: ' packet
read -r -p 'Authorized Kubernetes context: ' context
test -n "$context" && test "${packet:0:1}" = / &&
  test -r "$packet/receipt.json" && test -r "$tool" || exit 1
stage=$(mktemp -d)

for target in \
  'cronjob record-projection-consume /apis/batch/v1' \
  'cronjob record-projection-census /apis/batch/v1' \
  'podmonitoring record-projection-rebuild /apis/monitoring.googleapis.com/v1'; do
  read -r kind name api <<< "$target"
  kubectl --context "$context" -n "$ns" get "$kind" "$name" -o json > "$stage/current.json" || exit 1
  options="$stage/delete-$name.json"
  python3 "$tool" rollback --receipt "$packet/receipt.json" --current "$stage/current.json" \
    --out "$options" || exit 1
  uri="$api/namespaces/$ns/${kind}s/$name"
  kubectl --context "$context" delete --raw "$uri" -f "$options" || exit 1
  kubectl --context "$context" -n "$ns" wait --for=delete "$kind/$name" --timeout=120s || exit 1
done
```

If the repair forward patch took effect, generate the guarded inverse below
in the same rollback shell. If repair already
matches the receipt's intake spec, it needs no patch.

```bash
kubectl --context "$context" -n "$ns" get cronjob record-seal-repair -o json > "$stage/current.json"
python3 "$tool" rollback --receipt "$packet/receipt.json" --current "$stage/current.json" \
  --out "$packet/repair-inverse.json"
kubectl --context "$context" -n "$ns" patch cronjob record-seal-repair --type=json \
  --patch-file "$packet/repair-inverse.json" --dry-run=server -o json > "$stage/restore-admitted.json"
jq -e --slurpfile receipt "$packet/receipt.json" '.spec == $receipt[0].before' "$stage/restore-admitted.json"
```

Apply the admitted inverse patch without `--dry-run=server` and verify the
full repair spec equals intake, including the exact backend digest. Verify the
three new resources are gone and the HPA and four protected specs still match
intake. Do not use a Helm revision rollback for this packet.
