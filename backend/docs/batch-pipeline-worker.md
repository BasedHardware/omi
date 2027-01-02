# Batch pipeline worker

Default-off PR #21674. Claude leads shipment; Grok reviews pushes. Local tests,
index declarations, GPU benchmarks and production qualification are separate evidence.

## Current flow and measured bottlenecks

The legacy sync router saves uploads, claims a 45-day content ledger, creates
Redis progress and dispatches Cloud Tasks. The backfill sequencer serializes
owners before decode/VAD/STT and conversation merge. Redis run epochs fence
worker mutations. `diarizer/batch_main.py` is an independent batch service.

Lead's October 15 aggregate snapshot: approximately 1.07M jobs, 983 owners,
oldest six days; David reports 47 hours. Unbound/LEGACY capture classification
routes approximately 99% to backfill. One job per owner, queue concurrency
40 (now 60), and 18 Cloud Run instances × 6 concurrency at approximately
13 seconds/job constrain dispatch. Supplied GPU utilization is approximately
7%; batch pyannote T4 RTF is 0.04 and Parakeet L4 RTF 0.0025. The supplied
1.5 seconds/audio-hour batch estimate is not qualified full-chain capacity.
The optional legacy fresh-admission flags and Redis budget were retired in
[#24754](https://github.com/BasedHardware/omi/pull/24754). Recent unbound
uploads retain fresh routing only when legacy mode is `on`, including its
fail-safe path; `draining` and `dark` disable that promotion.

## Target, ownership and work units

Uploads land before compute; dedicated GPU workers pull across owners. Fresh
has strict priority over recent backfill (known age ≤7 days), then deep backfill
(older/unknown age). Duration-cost deficit round robin prevents one heavy owner
from monopolizing admission to compute. Compute is parallel per owner; merge
and projection preserve the order of admitted captures.

A owns cohort config, intake, scheduler/store, ordered log, serving supervision,
heartbeat, metrics, query/index declarations and associated tests. B owns GPU
chain, encrypted artifact adapters, model/runtime packaging and dedicated GPU
chart. C owns legacy-compatible projection, content-ledger integration,
enrichment and client completion. D owns deletion/protection fences, erasure
and retention. Shared types meet in `utils.batch_pipeline.contracts`; commits
name owned paths, preserve peers' edits and never stash or force-push.

Intake strictly decodes every uploaded frame to canonical PCM WAV, retaining
capture clocks. Consecutive files are packed into conversation/capture spans
up to one hour; small gaps become silence, larger gaps/overlaps start another
unit. Longer captures split at exact sample boundaries. These are queue units,
not five-minute chunks; B independently packs short model windows by length.
Original geolocation, recording-lineage and capture proof metadata are frozen
in a bounded ancillary WAV context chunk, encrypted with the audio.
Malformed/missing capture clocks or incomplete decode refuse the upload.
BYOK refuses cloud batch intake until a private worker path exists.

## Durable model and admission

Production/dev namespaces match explicit runtime stage and customer-data
Firestore; test namespaces require injected loopback emulator clients.
Jobs contain immutable segment/owner/capture identity, duration, priority,
unit kind, source conversation, privacy generation and encrypted audio URI.
Mutable state contains attempt, fenced token/deadline, retry time, result URI,
queue link and merge status. No transcript/audio bodies enter queue metadata.

One transaction binds content-ledger `dispatch_protocol=batch_v1`, the complete
sibling set and frozen projection binding, queue entries and durable
`intakes/bp_<job>` status. Simultaneous legacy/batch claims serialize on that
same content document. A duplicate follows its existing owner. Preexisting legacy receipts retain
the original cap, retry and missing-Redis recovery path; they never enter batch
staging. This is recorded protocol selection, not fallback after batch failure. Legacy claim,
bind and release paths refuse batch ownership even after Redis expiry or
cohort rollback. Pending batch claims have no TTL; completion starts retention.
An ambiguous admission reply never releases or dispatches a legacy twin.

Owner/class FIFO queues retain a 30-second duration DRR deficit. Owner-hash
selects one of 64 control documents, each holding three priority rings. Pull
queries eligible shards by minimum per-class virtual service, then transacts
only the selected shard. Service advances by audio seconds/active owners,
sharing capacity fairly across differently populated shards; DRR shares within
a shard. Idle shards rejoin at the indexed maximum service frontier, preventing
stale-history penalties or repeated empty/rejoin credit resets. Fresh shards are exhausted before lower classes. Ineligible heads
rotate; pool-specific 30s pauses avoid hot polling. Admission unpauses its shard.
Recovery migrates old global rings in bounded metadata-only transactions.

## Lease, merge and late-capture policy

Leases last 120s; concurrent heartbeats renew every 20s. Lost ownership forbids
publication. Explicit worker failures retry with exponential backoff capped at
600s until the lease attempt reaches `BATCH_PIPELINE_MAX_ATTEMPTS` (default 5,
valid integer 1–20; invalid values use 5). Configure the same ceiling on GPU
workers and serving API hosts; a restart is required to change it. Policy denials
and fatal-GPU deferrals refund the lease attempt. Lease expiry alone remains
recoverable and does not quarantine; the ceiling is checked on explicit failure.
Alert on first-failure age over 600s until success or terminal quarantine.
Fenced recovery records move to `privacy_blocked` in a separate transaction
that rechecks the fence; other owners continue. D still owns erasure.
Authenticated internal `redrive-dead` and owner status polling redrive historical
dead heads without skipping audio. Shutdown drains non-preemptible compute.

Merge selects the earliest currently pending `(capture_at, segment_id)`, fenced
by the owner revision. Each entry has a stable ID, predecessor and sequence;
C follows predecessors idempotently. A late capture is admitted normally (202),
retains its original clock and appends after the committed log tail. The capture
high watermark never regresses; committed history is never rewritten. Ordering
covers available pending captures, not unknown device audio.
`conversations.dart:810-923` handles only `sync_content_in_progress`409;
`local_wal_sync.dart` retains audio after202 and deletes only after completion.
No new client error contract is required.

| Firestore step, one segment | Reads (approximate) | Writes |
| --- | --- | --- |
| Authorize/register encrypted artifact |10|1|
| Admit |6 plus one frontier read on idle-shard activation|7; one owner shard|
| Pull |9 plus visited-owner privacy checks|job, queue, one shard|
| Heartbeat20s |6|1|
| Complete + ordered merge |14|4|
| Projection complete |15 plus conversation reads|ledger, usage, job, expiry|

Counts exclude retries/contention; empty priority probes add index reads.
Each metric refresh uses nine bounded queries (GPU pump cadence 15s). No ordinary admission/pull
writes the legacy global control; shard contention/load still needs qualification.

## Terminal quarantine and the visible gap

At the ceiling, one fenced transaction records `state=quarantined`,
`quarantine_reason=worker_failed`, `quarantined_at` and `recovery_state=held`.
`worker_failed` is a closed scheduler code; the worker's content-safe diagnostic
log owns any more specific model reason. The transaction clears the lease token,
clears `merge_pending`, removes retry age and increments the owner revision.
This serializes the skip against admission/merge; it does not manufacture a
result URI, silence receipt, successful log entry or projection watermark.
Stale completion, heartbeat, historical-dead redrive and repeated status polls
cannot revive this unit. Existing retries above the ceiling quarantine on their
next explicit failure, rather than on deployment or a metadata scan.

The successful result log links the successful unit before the gap directly to
the next successful unit. Earlier unfinished successful captures still block;
late-capture/high-watermark semantics are unchanged. A successful sibling of the
failed upload still persists/enriches through normal assignment. Once ready it
moves to `projection_state=quarantine_held`, retaining its ready receipt/cursor
but leaving the bounded projection sweep. Later uploads can project normally.
The failed upload cannot pass all-sibling accounting/client completion.

**What the conversation shows:** the quarantined unit performs no conversation
or transcript mutation. Existing live/legacy words remain; if none exist for
that span, it has no batch transcript words and no invented placeholder. Other
successful units use normal assignment. The durable upload status is `failed`,
with `failed_segments` and the closed `batch_worker_quarantined` error, no success
result and no further polling delay. This is a transcript gap, not recovery.
Once fenced recovery (below) owns the unit, recovery states `held`, `prepared`
and `running` poll as `processing` with a nonzero `poll_after_ms`; only a
terminal quarantine such as `failed_held` reports `failed`.

No legacy transcription is dispatched in this change. The upload-wide
`dispatch_protocol=batch_v1` claim and run fence remain intact; duplicate
uploads and legacy run binding cannot create a second projection. Quarantined
units and their held siblings retain registered encrypted artifacts/metadata
without completion TTL or cleanup. Privacy deletion still overrides retention.
Successful siblings' upload-wide usage completion also remains held. Operators
must track these retained obligations until recovery ships; flag rollback does
not release them or erase their audio.

`omi_batch_pipeline_events_total{event="quarantined"}` and
`{event="recovery_held"}` count accepted transitions, with content-free
`event=batch_quarantined reason=worker_failed attempt=<integer> recovery=held`
and `event=batch_recovery outcome=held reason=handoff_not_implemented` logs.
They emit after the transaction, outside worker exception scopes, with swallowed
telemetry failures. Repeated/stale fail calls do not emit again. Counters/logs
are best effort; durable quarantined job records are the authoritative census
(including an ambiguous commit reply or process death before telemetry).

### Fenced recovery follow-up

Status (2026-11-01): shipped. `utils/batch_pipeline/quarantine_recovery.py`
gives each held unit one fenced paid recovery (`recovery.epoch`/`token` on the
job). Prod census for the last 24h: 1,486 quarantines, 79% recovered and
committed, the rest awaiting recovery or terminal `failed_held`. Only
`failed_held` remains a transcript gap, and it needs a reviewed operator redrive
(`redrive_scope.py`). The design notes below are the original plan.

The existing legacy claim/run entry points own an entire upload, not one batch
unit. Clearing that claim or dispatching the whole upload could replay already
projected siblings. Recovery therefore needs a separate per-unit intent, keyed
by the immutable segment ID, atomically created only for a quarantined job with
no result/assignment receipt. The intent must carry a generation/run token and
privacy fence, keep ordinary batch pull/complete denied, and reuse the existing
sync prerecorded STT client on that unit's registered audio. Its result must
publish through the same stable batch assignment identity under the recovery
fence, never through a second whole-upload legacy claim. Repeated or lost-reply
handoffs must reconcile that durable result rather than transcribe/project twice.
Because later captures may already have committed, publish through the existing
late-capture log rules, preserving original clocks. Resume held sibling sweeps
and all-sibling accounting/retention only after every recovered unit has a durable
projection receipt. Validate intent retry, lease loss, privacy revocation,
late capture, crash-after-persist and exactly-once billing before enabling this
path. This follow-up is deliberately outside this quarantine-and-skip PR.

## Worker and protection interfaces

`WorkItem` names segment/owner, capture time, encrypted audio URI, duration,
priority, unit kind, optional conversation and pinned privacy generation.
`LeasedWork` adds token/attempt/deadline. B implements
`process_batch(Sequence[WorkItem]) -> Sequence[WorkResult]`; results may arrive
out of order. Each result supplies segment ID, encrypted URI and success/silence.
Missing/failed items retry up to the quarantine ceiling; decode/provider failures never become silence.

Artifact IO overlaps GPU work using one shared worker pool: up to
`BATCH_PIPELINE_WORKER_IO_CONCURRENCY` (default 5, `1` = serial, max 8) items
fetch/decrypt/decode ahead of the item on the GPU, and as many encrypted result
writes run while later items diarize. Prefetch stays inside the existing
two-audio-hour decode group and, beyond the next item, within 1800 audio seconds
ahead. Model calls, CUDA work and the chain lock stay on the calling thread; a
fatal GPU error waits for outstanding IO before the flight raises.

Each pump lane may submit its first fetch/decode before acquiring the GPU lock.
These prepared attempts share a strict 1800-audio-second budget across all lanes;
oversize units take ordinary locked decode. An attempt-local handle carries its
audio, language and capture stream, never another lease's cached context. Stop
and lost-lease paths cancel queued preparation while a lane waits. After GPU
dispatch, the current bounded chain drains; the waiting-lane watcher is stopped
and joined before dispatch. Running IO drains before renewal ends.
The first prepared unit counts against this budget until
its lane finishes; the existing active-flight prefetch/group bounds still apply.

The final bounded persist tail settles after CUDA quiescence and release of the
pump GPU lock. Leases keep renewing through settlement and fenced publication.
Only settled writes produce WorkResults; a persist failure takes the same
per-unit failure/recovery path. Token, privacy and ordered-merge checks remain
authoritative. Set Helm `worker.ioConcurrency=1` to remove preparation and
restore serial artifact IO, including persistence under the model lock.

`omi_batch_pipeline_completed_audio_seconds_total{outcome="success"|"silence"|"no_recoverable_speech"}`
counts admitted capture seconds only on a new fenced completion, including
silence; duplicate completion receipts contribute zero. It is not a projection
or vendor-spend denominator. `events{event="requeued"}` counts retry-to-ready
wakeups; `retry` now counts actual worker failures. Admission receipt outcomes
are `received`, `timeout`, `transport`, `invalid_receipt`, and `unconfigured`.

CPU-only strict VAD runs as record-only decode work. Its result never gates VAD,
ASR, diarization, persistence or publication. The shadow counter records
`evaluated`, `strict_silent`, `strict_silent_pyannote_nonempty`, and `unavailable`
(including a missing pyannote comparison); synthetic shadow traffic is excluded.
Units are sampled deterministically by segment hash at
`BATCH_PIPELINE_STRICT_VAD_SHADOW_PERCENT` (default 0; 10 or 100 restores
shadow sampling), so a re-leased unit samples identically and
unsampled units emit no shadow counters or stage timings.
Thread CPU seconds and the optional `strict_vad_shadow` wall stage measure its
cost. Local Apple Silicon synthetic silence/tone measurements at 60 seconds
were 0.278/0.280 CPU seconds (about 0.47% of audio duration); first ONNX setup
cost 0.094 CPU seconds. This is not an L4 CPU-cost certificate.
No new model forward or GPU synchronization is added.

B's dedicated process composes A's `Pump`, a fresh `PoolCapacity` callback and
CUDA synchronization. Optional service-OIDC pull/heartbeat/complete/fail APIs
use the same contract. Production jobs require an OIDC compute-admission seal from the backend before
inference. Fresh restrictions are rechecked; backfill reserves the full-content
audio upper bound with existing content-idempotent policy. Refusals defer without
using failure attempts. No configured policy client means no GPU spend.
C projection runs on the backend, including durable
sweep and legacy playback/enrichment. D checks account/source deletion,
protection and generation inside each mutation transaction. Encrypted,
owner-bound, generation-pinned objects have a pre-upload deletion outbox.
Completion-only retention never expires pending work.
The optional sync-off `voice_evidence` artifact is an explicit exception:
[ADR-0004 retention](batch-voice-evidence-retention.md) enforces a capture-based
24h deadline even for pending work, shortened to completion +1h. It contains no
audio and never extends accepted-audio retention or incident preservation.

## Capacity and autoscaling

The dedicated runtime exports `omi_batch_pipeline_stage_seconds{stage=...}`
for pull, maintenance, admission, full worker flight, publication, ordered merge,
and projection, plus fetch/decode, VAD, window assembly, ASR, padded retry,
diarization, encrypted result persistence, and final CUDA synchronization.
Timings include failed operations and executor wait; a prefetched fetch/decode
is measured where it executes, not at the later consuming wait. `pump_cycle` contains the
whole pass; `worker_flight` contains worker leaves and CUDA synchronization.
Do not add parent and child sums. Model leaves measure host-observed wall time,
not isolated CUDA kernel occupancy. Unattributed worker time includes validation,
packing and policy callbacks. Four contiguous phases split each GPU chain group:
`chain_vad_phase` (decode wait, VAD, windows), `chain_asr_phase` (left context,
admission, ASR, word clocks), `chain_assemble_phase` (word assembly, padded retry,
silence disposition, single-speaker triage) and `chain_diarize_phase` (diarization
and persist hand-off). Leaves that run on the chain thread inside a phase are
`prefetch_wait`, `vad`, `windows` (VAD phase), `asr` (ASR phase), `asr_recovery`
(assemble phase) and `diarize`/`flight_diarize` (diarize phase); a phase minus
only those is host work that still holds the GPU lock. `fetch_decode` and
IO-pool `persist` run off the chain thread and may outlast the phase, so never
subtract them from a phase. `prefetch_wait` is the chain's wait on an IO-pool decode. No owner, segment, URI, or exception labels exist.
Divide a stage's rate of `_sum` by the worker-scoped leased-event rate for an
amortized seconds-per-leased-job view; use its `_count` for per-call means.

The production adapter reads local Prometheus, while the worker's `PodMonitoring`
feeds managed Prometheus. Both the local `batch-pipeline-worker-metrics` scrape
and the external queue-age rule must be installed. Verify the external metrics
API returns fresh values for the exact namespace/release and all three classes
before enabling HPA. A healthy adapter APIService alone is insufficient. Samples
older than 60 seconds must be absent, including a pump blocked in a long flight.
Prewarm replicas before admission ramps: the chart records cold GPU/model startup
exceeding 600 seconds; queue-age HPA is overflow protection, not immediate capacity.

Conversation units run only on dedicated batch GPUs. The shared-live pool kind
is retired: the scheduler never leases work onto a live GPU and the worker
rejects any pool kind other than `dedicated_batch`. Non-preemptible work never
moves onto live Parakeet pods merely because it is 03:00Z. The approximately 25%
listen trough is an opportunity to measure slack, not permission to run.

Export oldest pending/ready/retry age per class, freshness, admission-to-lease owner
wait, transition rates/jobs per second, and GPU utilization/headroom. No owner
labels. Queue age is an SLO diagnostic, not a replica demand multiplier: a parked
allowance hold can re-enter `ready` after its backoff while keeping a days-old
enqueue time. One such row must not buy the entire GPU ceiling. Evaluated policy
defers also export their bounded hold reason
(`omi_batch_pipeline_admission_hold_reasons_total{reason}`, the closed
`AdmissionHoldReason` enum; anything unrecognized folds to `unknown`), so the
cycling-hold population can be split by spend class without reading job rows.

The chart default and rollback use `omi_batch_pipeline_admissible_ready_units`,
an indexed aggregate over ready, merge-pending, currently available work whose
compute status is `unattempted` or `allowed`. New admission records `unattempted`.
It does not authorize a paid call. Existing workers replace that status with
allowed/held or clear it on an unevaluated refusal, so mixed worker versions
cannot leave a separate eligibility bit true. Held/parked/unevaluated and
unmarked legacy debt do not request new GPUs; warm workers still drain them
under the existing funding/privacy checks. No historical backfill is required.

The count is a limited `count()` (SCA-6363): Firestore bills one read per 1,000
matched entries, so each caller caps it strictly above its own threshold, and the
worker caps the admissible series at `BATCH_READY_COUNT_HPA_CAP`, which the chart renders
as 2 x maxReplicas x the ready target (984 for 12 workers at 41 units each).
When scaling on admissible demand, a count at or above the cap drives the HPA
to maxReplicas even with controller tolerance just below 1.
`omi_batch_pipeline_admissible_ready_units_capped{priority}`
is 1 while a class sits at the cap; the queue leader exports the true backlog as
`omi_batch_pipeline_admissible_ready_units_uncapped` every 300 s.
`BATCH_READY_COUNT_CAP_ENABLED=false` restores uncapped counts everywhere.

The three priority counts publish atomically with a separate capacity freshness
clock. Only the dedicated worker's supervised sampler runs these aggregates;
serving requests keep their existing gauges without scanning GPU capacity.
A capacity-query failure leaves its clock unchanged and cannot fail recovery
or projection. The adapter requires all three classes younger than 60 seconds, takes the
maximum per class across identical worker samplers, then sums the classes.
Absent/stale/partial data stays unavailable; never replace it with zero or sum
the same global queue once per replica.

Production values select `autoscaling.useClaimableReady=true`. The metric
`omi_batch_pipeline_claimable_ready_units{priority}`
estimates units reachable through the batch queue, without reserving
a slot or authorizing compute. Compare it with the uncapped counts above.
`omi_batch_pipeline_claimable_excluded_units{priority,reason}` counts distinct
units behind a privacy or duration gate, at that gate, on a backed-off shard,
or outside an active queue. Protected work that can splice through a writable
predecessor remains reachable. Repeat visits to a parked owner add no units.
The census estimates reachable inventory over successive pulls. It does not
predict pull order, concurrent claims, or subsequent admission decisions.

One sampling worker renews a 480-second lease every 300 seconds. Each pass has a 90-second
deadline and one read-only Firestore snapshot. A limited count scans at most
16,385 matching index entries (up to 17 billed reads). Above 16,384 due rows
the scan stops there and the same snapshot runs a bounded census instead
(SCA-5987). It walks the active scheduler rings head-first, skips a FIFO whose head
fails the privacy or duration gate or whose shard priority is backed off, and stops at
1,024 reachable units. The HPA saturates at 12 x 41 = 492, so the cap does not change
scaling. Its reads share the 8,192 point-read cap. It gates heads only and omits
protected splices behind a parked head. It walks FRESH rings, then RECENT, then DEEP,
one priority per batch, so the foreground count is complete before DEEP takes what is
left of the cap. Each class publishes only its reachable
count, with no growth term, and `omi_batch_pipeline_claimable_bounded` reads 1.
Otherwise the pass reads at most 16,384 projected job
documents and 8,192 projected queue, shard and privacy documents, including
missing keys. That is at most 24,593 reads per pass plus lease coordination.
Between walks the holder reuses each complete capacity refresh. For each class
it reports the larger of the last reachable count and current admissible count
minus the last excluded count. Only that holder widens each limited aggregate
by its class exclusions so a burst behind a saturated count remains visible.
This adds no queries. Up to 16,384 excluded units across three classes can
add at most 19 billed index reads per capped refresh. The original admissible
gauge retains its cap. New blocked arrivals can temporarily overstate demand.
An unblock or replacement without net growth can wait until the next census.

The adapter serves exact `omi_batch_pipeline_claimable_ready_units` (preserving `0`
when every due row is excluded) whenever all three priorities are present from one
source with `omi_batch_pipeline_claimable_refreshed_at_seconds` younger than 180
seconds and `omi_batch_pipeline_claimable_census_at_seconds` younger than 480
seconds. The former dates the capacity estimate and the latter dates its gate
evidence. Same-token renewal keeps the previous complete census until replacement.
When a failed walk (including an exhausted bounded census) or lost lease causes
the claimable clocks to expire, the adapter falls back (`or`) to fresh three-priority
`omi_batch_pipeline_admissible_ready_units` (`omi_batch_pipeline_capacity_refreshed_at_seconds < 120`;
a 45 s refresh plus reads and scrape lands at 60–80 s),
matching the prior admissible HPA baseline during backlog surges rather than dropping
the metric. An incomplete capacity refresh never advances its clock; if capacity
refreshes themselves become stale (`>= 120s`), both branches return empty so the HPA
still fails closed (blocking scale-down while allowing GPU-chain scale-up).

Production also sets `autoscaling.claimableExcludesDeep=true` (SCA-5987, 2026-12-18):
the HPA reads `omi_batch_pipeline_foreground_claimable_ready_units`, the same rule over
FRESH and RECENT only, with the same admissible fallback over those two classes. DEEP
is idle-only work (audio admitted more than 15 minutes after capture, backfill older
than 7 days, released holds). The scheduler leases it only when foreground work is idle,
and the pump times deep-only flights as `worker_flight_deep`, outside the chain metric.
Counting it in the backlog signal let a 175k-unit overnight DEEP backlog, and the
bounded census's 1,024 cap, hold all 12 replicas while foreground work needed 6 to 8.
DEEP now drains on the capacity foreground work leaves idle. On 12-18 the replay
modeled the morning DEEP drain finishing about 20 to 50 minutes later.
Release order: the adapter upgrade first. Before the batch Helm update, confirm that
`/apis/external.metrics.k8s.io/v1beta1/namespaces/prod-omi-backend/omi_batch_pipeline_foreground_claimable_ready_units`
returns an item. An unserved External metric leaves the HPA at FailedGetExternalMetric,
holding its current replica count in both directions.
Rollback: `autoscaling.claimableExcludesDeep=false`, an HPA-only Helm update with zero
pod restarts. Watch `omi_batch_pipeline_admissible_ready_units_uncapped{priority="deep"}`
and the deep ready age. The falsifier: the DEEP stock does not return to its daytime
plateau (about 933 units on 12-17) by 13Z, or the RECENT ready age, excluding the
privacy-parked floor, rises.

Before applying the production values, verify the sampler, adapter ConfigMap
(including the Rev 30 surge fallback), and continuous freshness on
`external.metrics.k8s.io` across sampler handovers, plus divergence evidence
comparing `omi_batch_pipeline_claimable_excluded_units` against the served
value (not merely absence of gaps, since the admissible fallback covers census
overflow). Compare queue waits and fresh p50/p90 with the admissible baseline
and reject any regression. If coverage drops or waits regress, set
`autoscaling.useClaimableReady=false` in an HPA-only Helm update (zero pod
restarts) first before rolling the adapter back to a pre-fallback revision. The
GPU-chain signal, targets, rate limits and replica bounds stay unchanged.

Production values hold a six-worker on-demand GPU floor (David, 2026-11-20;
four from 11-01, three before) so batch keeps GPUs through vendor outages and
L4 stockouts; the node pool minimum matches it and workers roll in place with
`maxSurge: 0`. A floor of twelve (2026-12-01, so the weekday peak starts with
its nodes standing) was committed but never applied, and the owner set the
floor back to six on 2026-12-09 on cost. Twelve is the pool's current maximum
(it was lowered after the 3 -> 16 step described below), so the fleet cannot
grow past twelve until the operator raises that maximum. See `docs/runbooks/batch-vendor-routing-capacity.md`.
The qualified cutover shape (lead f05065, 10-28) is a single OD-pinned HPA,
now at floor 6 with a ceiling target of 24: every replica pins to
`batch-pipeline-pool`, so the guaranteed floor and scale-out never depend on
Spot (persistent L4 Spot stockout; Spot L4 bills above on-demand). The latent
balanced-pool machinery stays available for non-production explicit-budget
tests. The chart rejects it when the stage, values namespace, or Helm release
namespace marks a production install, including even replica overrides. Going
above 16 replicas is a second, separately qualified step; never pre-provision
nodes. When the scaler is enabled, op1 raises `batch-pipeline-pool`'s node
maximum (3 -> 16) in the same reviewed
qualification window, using a real scale-up during the 25% soak as the
scheduling proof.

The production HPA takes the higher recommendation from claimable-ready backlog
(`targetQueuedUnitsPerWorker=41`) and fleet `worker_flight` wall seconds per
second (`targetChainBusyPerWorker=0.56`). The adapter deduplicates the two scrape
jobs per pod and sums their 10m rates. Ready backlog protects claim-bound work;
chain occupancy protects healthy drains with little ready backlog. The timer
includes executor wait and host-side serial work, rather than CUDA/ASR seconds.
The pump takes its GPU slot before starting the timer, so `pipelineDepth=2` does
not double-count slot wait. Production must keep stage profiling enabled.

The reverted 40/0.6 retune (#24481, reverted by #24493 before cluster apply)
starved 35 minutes in the existing 24h replay. At the historical 4/16 bounds,
the replacement had 3h fixture mean/max 4.34/5 with zero hot minutes and 24h
mean/max 6.37/15 with zero starvation and backlog dominance. The historical
current-volume step model had a worst wait of 3.35 minutes and caught up in
10 minutes. The 3h fixture has mean/max 6.0/6 at the production floor of 6 with either
ceiling (12, or the target 24) and 12.0/12 at a floor of 12, with zero hot minutes. These are fixture/model results, not production throughput or
p95 qualification. The [search frontier](batch-pipeline-hpa-frontier.md) records
the grid, rejected candidates, model limitations, and reproducible command.

The historical 4/16 synthetic 3.7x full-volume sensitivity model has mean/max 11.46/16 and six
hot minutes; peak 5m demand needs 18 workers at the 0.85 hot threshold. Full
volume is unqualified under the unchanged 16-pod ceiling. Apply only at current
volume, watch one shed cycle plus 24h, and decide capacity before streaming
retirement raises batch volume. Keep the 1800s stabilization and one pod per
600s stockout policy; the older replay does not faithfully enforce that period.
The chain metric and adapter stay unchanged. Kill switch: restore targets
32/0.5 with the same floor of 6, the same ceiling (target 24; 12 until applied) and downscale policy, or roll back the Helm
release after checking its saved values/image. No new environment setting.

For this HPA retune's regression, the lead restores targets 32/0.5 with the HPA
on, the floor of 6, the ceiling unchanged (target 24; 12 until applied) and the existing downscale policy. For a separate whole-worker
qualification failure, the lead restores the privately captured known-good
image/runtime bindings while preserving the production floor of six Ready
on-demand workers. Capture release values/manifest before either operation;
keep the image pinned and the 1500s SIGTERM drain intact. Verify the single OD
deployment/image, HPA budget and count classes. Production has no Spot companion.
Queue latency, useful throughput, GPU duty and the cost ledger gate expansion.

## Stage profiling (metrics-only)

`BATCH_PIPELINE_STAGE_PROFILING_ENABLED` gates the dedicated runtime's
`omi_batch_pipeline_stage_seconds{stage=...}` wall-clock histogram. Default on
only when `OMI_ENV_STAGE=dev`; prod and an unset stage stay off, and an explicit
`true`/`false` (1/0, on/off, yes/no; malformed values fall back to the stage
default) overrides, so local/offline can opt in. The histogram is created once
at worker startup on the worker's own explicit `CollectorRegistry` — the same
`/metrics` endpoint as the queue gauges — and a disabled or unwired
`StageTimings` instance is a pure pass-through: no runtime behavior, precision,
or concurrency change, and no scrape difference outside dev.

Pump-side stages: `pump_cycle` (one full maintain+flight pass), `maintenance`
(expired-lease recovery, result_ready sweep, hold pages, leader lease),
`pull` (one scheduler attempt including executor wait), `admission` (compute-admission authorization),
`renew` (lease heartbeat rechecks), `publication` (every lease-fenced scheduler
transition: defer/fail/complete/release), `ordered_merge` (per-owner commits),
`projection` (pending projection and on-committed callbacks), and
`worker_flight` (executor wait plus the whole GPU chain, including its CUDA
quiescence `cuda_sync`). The pump's GPU-slot wait precedes `worker_flight`
and is included only in its parent `pump_cycle`, not the worker timer.

Each `pull` has nested timers. `pull_queue` ends when the executor thread
starts the claim, including any saturation retries. `pull_firestore` or
`pull_go` measures the scheduler call on that thread, including empty
responses and exceptions. A fallback makes another attempt with its own
queue wait. A stop observed on the thread can skip the call. Compare sums
over the same interval. Adding the parent to the nested timers double
counts the wait and scheduler time.

Worker-chain leaves: `fetch_decode` (download+decrypt+decode of one unit),
`vad`, `windows` (speech window assembly), `asr` (batched `transcribe_batch`),
`asr_recovery` (the padded retry, including cap-dispatch callbacks),
`flight_segment`/`flight_diarize` (packed pyannote segmentation and packed
embedding+clustering passes), `diarize` (serial per-unit diarization including
speech compaction), `persist` (encrypt+upload), `cuda_sync` (the pre-existing
final synchronize; profiling adds no new GPU synchronization).

Timings include failed operations and executor wait; a prefetched fetch/decode
and a submitted persist are measured where they execute (background IO threads),
not at the later consuming wait. `pump_cycle` contains the whole pass and
`worker_flight` contains the worker leaves and CUDA synchronization: never add
parent and child sums. `asr`, `asr_recovery` and the packed flight stages are
batched across windows/units of several leased jobs, so one observation is not
one lease: divide a stage's `_sum` rate by the worker-scoped leased-event rate
(`omi_batch_pipeline_events_total{event="leased"}`) for an amortized
seconds-per-leased-job view, and use `_count` for per-call means. Model leaves
measure host-observed wall time, not isolated CUDA kernel occupancy. Speaker
embedding is timed at pyannote's existing `get_embeddings` hook (`embedding`),
and at the shared-trunk packed forward (`flight_embedding`). The latter is
nested inside `embedding` on a speech-only shared-trunk call; never add them.
Full-unit packed calls may compute `flight_embedding` before cached per-unit
hook reads. Both are children of diarization, not additional critical-path time.
The worker also exposes `download_metadata`, `download`, `decrypt`, `decode`,
`encrypt`, `artifact_register` and `upload` on the actual artifact IO thread.
Download metadata is a separate GCS request. Encryption/upload/registration are
children of `persist`; download/decrypt/decode are children of `fetch_decode`.
Outside the dedicated worker's active context these artifact timers are no-ops.
Retained-audio manifests also time each generation-pinned source download,
framed decryption and codec decode/resample. One lease may contain several
source objects, so these leaf percentiles are per operation, not per lease.
Per-call p50/p95 for batched stages are batch percentiles; dividing them by
batch size does not produce per-lease percentiles. Use the summed-time/leased
count normalization above for amortized per-lease cost.
Unattributed worker time includes validation, packing, policy callbacks, the
live-reuse lookup, silence inspection and left-context assembly. Optional or
skipped stages (silence units, packed-flight fallbacks, recovery paths not
taken) emit no samples. No owner, segment, URI, or exception labels exist, and
a telemetry failure (clock or observe) is swallowed: it can never invalidate
compute or a durable transition.

## Flags, rollout and rollback

Admission requires `BATCH_PIPELINE_ENABLED=true` plus explicit UID allowlist or
stable SHA-256 percentage; defaults are false/empty/zero. Configuration of
providers alone cannot select real uploads. `BATCH_PIPELINE_SERVING_ENABLED`
and B's worker switch independently default off. Enable qualified drain/worker
infrastructure before a cohort; keep them enabled during admission rollback.
VAD compaction remains off.

Lead's rollout: hermetic/emulator → isolated dev synthetic identity → David
only → 1% → 5% → all, at least 12 hours between cohorts. Require production
indexes READY, retirement of pre-protocol intake revisions, privacy/deletion,
playback, accounting, lineage and full-chain
quality/capacity acceptance before expansion. Inspect per-class age, per-owner
wait, throughput, GPU use, errors, duplicate/projected receipts and live latency.
Multipart projection/deletion still requires rollout qualification.

For GPU worker replacements, keep `maxUnavailable: 1` and verify that
at most one worker is out of service. With runnable work, confirm that the
replacement takes its first lease before proceeding to the next replacement.
Use per-pod lease or processing evidence. Readiness and a successful empty
pull alone do not prove a lease. Hold the rollout if capacity is unavailable
or the new worker cannot take work. Check delivery again after recovery.

Turning admission off returns new unowned uploads to legacy; existing batch
claims drain through their recorded protocol. Never copy in-flight work into
legacy or purge pending artifacts to roll back. Detailed RPC/index/operator
settings are in `batch-pipeline-serving.md`; no merge/deploy is authorized here.

With dark `BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED=true`, both exhausted
padded `empty_asr` and `no_owned_words` hand off immediately to the existing
fenced CPU recovery lane. Strict local VAD on the original unit makes the final
silence decision; the GPU worker never infers silence from empty text or from
words outside its core. Speech gets the once-only legacy recovery attempt.
See [serving recovery](batch-pipeline-serving.md#dark-empty-asr-disposition) for
closed diagnostics, historical held-unit disposition and rollback semantics.

### Control-loop read and latency budget

Worker defaults ship on. `worker.controlCandidateFanout` maps to
`BATCH_CONTROL_CANDIDATE_FANOUT` (16; integer clamp 1–64, malformed → 16).
Each spread-mode priority pass queries one sorted candidate list, excludes busy
claims locally, and uses at most one extra query at the previous 64-shard width
when the full candidate window is busy or a committed control change needs a
refresh. These paths share one refresh budget: at most two queries per priority
pass, and the ordinary productive pull still reads only its initial window.
Eligible deficit rounds keep retrying the head, so fresh work cannot be bypassed.
Service remains the primary rank and worker affinity breaks ties within the
bounded query prefix. Set 64 to restore the previous query width; list reuse
remains active. `BATCH_SHARD_SPREAD_ENABLED=false` restores legacy selection.

`worker.firestoreReadLevers: '{}'` is the default. The retired WQ12
`batch_privacy_memoize` lever and its transaction snapshot dedupe are removed;
privacy checks retain the live walk and WQ26 token fencing. The string setting
avoids Helm deep-map merging when operators supply a complete lever literal.
The token-fenced negative lookup rollout is documented in
[privacy-check-shadow.md](runbooks/privacy-check-shadow.md).

`worker.admissionParallelCalls` maps to `BATCH_ADMISSION_PARALLEL_CALLS`
(default true; false restores serial flight calls). First-seen owner groups are
packed into calls of at most four leases. Up to four owner-disjoint calls run
on the dedicated admission executor, orchestrated asynchronously. Shared-owner
calls stay serial within one Pump/process, including across flights and
synchronous provider re-checks. Locks last until the HTTP leaf returns after an async timeout. The
server's eight-second clamp, fail-closed receipts, flight size and serial outer
timeout bound remain unchanged. The synchronous provider dispatch re-check
remains serial to keep thread-pool coordinators from waiting on child pools.
Same-owner admission can still overlap across worker pods; the existing
per-replica funding/fair-use check-then-act overshoot bound is unchanged.

`worker.idlePollMaxSeconds` maps to `BATCH_PIPELINE_IDLE_POLL_MAX_SECONDS`
(default 10, finite clamp 2–30 seconds; malformed → 10). Empty lane waits follow
2, 4, 8, 10, 10 seconds; productive work resets the next empty wait to 2 seconds.
Set 2 to restore fixed polling. Maintenance has an independent one-second task
for both one- and multi-flight pumps, and production queue gauges keep their
independent runtime sampler. Shutdown interrupts every idle wait.

Lead apply steps (this change does not deploy): publish the reviewed worker
image through the normal release workflow, then upgrade the existing worker
release using the prod values and that immutable image digest. Confirm the
four rendered env values on every worker variant/process. At flat throughput,
soak 24 hours watching custody_missing, terminal_speech, failed_held_speech,
T3 obligation age (900-second trip), the two-hour timeliness alarm, pull backoff,
and admission timeout/unevaluated shares. Compare completed audio seconds per
pod-hour and DCGM utilization. Arm rollback automation only after a full new-state
lookback window. On regression, set fanout 64, parallel false, idle max 2 and
lever JSON string `'{}'` and roll worker pods through the same Helm release. No index or
schema change is required. Claimed read/cost/throughput savings are estimates;
this PR does not establish production acceptance or measured savings.
