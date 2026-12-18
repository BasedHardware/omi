# Batch pipeline

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

## Dev GPU feed replay

The isolated [Go feeder](../../../backend-go/internal/gpufeed/README.md) sends
one to eight units per [private socket flight](../../../backend-go/internal/adapters/gpuipc/README.md).
The worker calls `process_batch` once per flight and returns dispositions in
request order. The model window limit remains independent of the flight size.
This replay does not change production admission or serving configuration.

## Batch final pass binding

`BATCH_FINAL_PASS_ENABLED` defaults on; production binds it explicitly on Cloud
Run backend/sync/sync-backfill/integration and via the shared ConfigMap on GKE
backend-listen/Pusher and installed sync workers. Direct and queued final passes
share one conversation/unit-membership obligation; direct terminal settlement
follows canonical persistence. Live or closed claims permit manual overlays but
no second automatic pass. See the [serving and rollback contract](../runbooks/batch-conversation-speakers.md#rollback-on-every-serving-runtime).

Prerecorded Modulate STT/LID and Parakeet v1/v2 POST boundaries count attempted
audio payload bytes in `omi_prerecorded_vendor_payload_bytes_total` with fixed
provider/endpoint labels. Retries count each attempt; breaker refusals count none.
No audio, URL, user or job identity enters the metric. The two routine STT
`*_prerecorded_from_bytes bytes_len` breadcrumbs are DEBUG; errors and existing
outcome metrics remain unchanged. See [sync egress attribution](../runbooks/sync-egress-attribution.md).

## Pre-recorded Modulate credit-refusal failover

`PRERECORDED_SONIOX_FAILOVER_ENABLED` defaults to `true` and is explicitly declared
on every pre-recorded runtime co-host. Only a typed Modulate credit/quota refusal
or an open Modulate breaker retries the same WAV once through the existing Soniox
batch client. Soniox must accept the resolved language hint (or `multi` auto-detection)
and its positive duration must not exceed two hours. Empty transcripts, client or
validation errors, plain rate limits, other transient errors, and timeouts of a
posted request whose billing state is unknown keep the original Modulate behavior.
A Soniox 429 returns the original Modulate failure class without another provider
loop. Successful fallback reports `provider=modulate,to=soniox,outcome=recovered`;
failure reports `exhausted`; both use `component=stt_prerecorded` with the bounded
`provider_budget_exhausted` or `circuit_open` reason. Soniox audio seconds
use `omi_prerecorded_vendor_audio_seconds_total{provider=soniox}`.

Held-piece recovery and prompt-verification coordinators retain their existing single-provider attempt budgets. A prior failed Modulate POST suppresses cross-vendor failover even if a later retry receives a credit refusal. Direct authentication/client refusals do not fail over; a request refused locally by an open breaker can fail over as specified.

Rollback sets `PRERECORDED_SONIOX_FAILOVER_ENABLED=false` everywhere it is declared.
No Deepgram route or ordinary `soniox` pre-recorded model token is added.

### Flagged shared batch diarization

Production stage B binds authoritative diarization for the private
`transcription-final-pass` cohort on backend,
backend-sync, backend-sync-backfill and pusher through the shared Gateway
`/diarizer-batch` prefix. Sync is enabled from B onward; A disables both sync
and live authoritative promotion. Offline/backfill recordings bypass
pusher shadow admission, so acceptance checks the sync pipeline output. Exact env stages, caps,
acceptance gates and rollback: [batch cohort ramp](../diarizer-batch-cohort.md).

`TRANSCRIPTION_FINAL_PASS_DIARIZER=legacy` preserves the current shadow and sync
paths. `pyannote_shadow` admits the private `transcription-final-pass` cohort or
`TRANSCRIPTION_FINAL_PASS_PERCENT`. The former UID env list remains a migration
fallback only. `TRANSCRIPTION_FINAL_PASS_BACKEND` selects
`pyannote` (default), `legacy_ahc`, or the contract-compatible `nemotron` HTTP
adapter. The latter requires its own serving endpoint and qualification.

The shadow worker retains the already decoded registered PCM with exact silence
padding between capture chunks; it sends no second storage download. Anonymous
turns, overlaps, centroid evidence, embedding-space identity and provider version
travel through one `DiarizationResult`. Community-1 exclusive turns determine each
word by maximum overlap; midpoint breaks a tie and gaps abstain. Centroids use the
same pinned WeSpeaker v2 space as enrollments; incompatible spaces abstain from
naming. The roster builder preserves person entitlements. Centroid naming keeps
conversation-resolution thresholds, evidence minimum and owner arbitration;
public provenance uses `speaker_label_provenance.project_source`.

A sufficiently covered AHC result containing exactly one evidenced voice skips
pyannote and uses the same assignment/naming stage. Missing/partial evidence never
qualifies for this shortcut. V1 comparisons remain in `transcription_shadow_results/v1`;
v2 scalar outcomes/comparisons are separate. No private text or vectors enter metrics.

`TRANSCRIPTION_FINAL_PASS_SYNC_ENABLED=false` independently gates sync/WAL cutover.
When enabled for the same cohort, sync reuses its matching/storage WAV download
and passes absolute provider word clocks through the same triage, diarizer and naming seam.
It returns the legacy first-word origin; like legacy segments, sync intake adds the
first word's offset back, so persisted segments use the VAD file's `started_at` origin
(shared with its stored audio) and two-decimal clocks.
Failure retains legacy matching; manual owner reservations remain authoritative.
Live matching enters through an adapter preserving its clip policy unchanged.

`TRANSCRIPTION_FINAL_PASS_AUTHORITATIVE=false` independently gates record replacement.
Promotion requires complete audio and a current completed, unlocked conversation
revision. A transaction rechecks rollout, deletion and revision, verifies segment
correspondence, and changes only speaker fields on stored segments. Stored text,
IDs, clocks, translations and structured source IDs remain unchanged. Manual
receipts are resolved to the retained IDs; person edits and either direction of a
bare legacy `is_user` disagreement are protected. Conflicting speakers within a
stored segment, unsafe mappings, translation materializations and app/note derived
references block promotion. The existing encryption boundary protects the write.
This background speaker update does not rerun downstream memory
or summary jobs; authoritative rollout must qualify that integration before enablement.

Deploy the additive diarizer image first, then a separate batch Helm release
(`batch_main:app`, `DIARIZATION_V2_ENABLED=true`) on its own GPUs, then backend
and pusher with all cutover flags off, then a separately reviewed cohort flag PR.
The default embedding/v1 app eagerly warms its models before TCP readiness and
keeps concurrent legacy routes without the batch lock. The batch app warms its
models before listening; failures abort startup. `/v2/diarization` is reached
only through the shared internal Gateway `/diarizer-batch` prefix. Cloud Run
cannot use ClusterIP DNS. Production batch runs on the dedicated tainted T4
`diarizer-batch-pool`, with a one-pod David-only floor; qualify the direct per-pod
Prometheus queue scrape and adapter rule before ramping. Exact install/metric/cohort gates: `scripts/diarization_eval/batch_install.md`. See `scripts/diarization_eval/capacity.md`
for routing and the opt-in release overlay; verify caller reachability before
cohort enablement.
The lead-owned [Spot T4 apply packet](../runbooks/diarizer-batch-spot.md) adds a
warm on-demand Deployment in the same batch release and shared Ready endpoints; its fleet
apply and preemption qualification remain separate from a chart merge.
Rollback: disable authoritative/sync flags first, set mode to `legacy`, then restore
previous backend and diarizer image digests if needed. No stored-history reversal
is automatic. Shared scorer instructions: `scripts/diarization_eval/README.md`.

### Sync batch final-pass admission

The optional sync final pass shares a fleet Redis budget across fresh and backfill
(10 audio-hours and 1,000 attempts per UTC hour) and one in-flight call per process.
Admission refuses immediately, before embeddings and batch work. Redis connect/read
I/O has finite 0.5s timeouts; a stalled peer cannot retain the final-pass slot. Exhaustion, Redis
failure or invalid limits retains legacy speakers and logs
`event=sync_final_pass outcome=skipped_budget`. Retries consume another reservation.
`TRANSCRIPTION_SYNC_FINAL_PASS_HOURLY_AUDIO_HOURS` and
`TRANSCRIPTION_SYNC_FINAL_PASS_HOURLY_REQUESTS` declare the limits. Production defaults stay at stage B (David-only); selecting complete
stage C explicitly enables 1% plus David on all four hosts. Outcome/failure logs use the full
SHA-256 of `sync-final-pass:` plus UID for correlation, with no identity metric label.

Long-audio batch qualification uses the same final-pass HTTP client and public
corpus only; see [the stage C load method and probe commands](../diarizer-batch-stagec-load.md).
Its wall/RTF scenarios remain unqualified until the lead fills the timing table.

### Protected record custody

Under `to_go`, `go` or `to_python`, Python may finish native `record_pending`
reservations for protected and external (`go_batch_external=true`) owners,
even after the percentage closes. Admission checks the owner, conversation,
privacy generation, canonical record identity and current seal, then claims
the ledger with the jobs. Partial pages also check the parent ledger.
Under `go` and `to_python`, only native results may append to the Python log.
Ordinary sync and WAL fences remain in force. During `to_python`, ordinary
Python admission and merge wait for sealed handback to complete.

Only eligible listed protected owners with `GO_BATCH_NATIVE_RECORD_ROUTE=on`
may submit native audio to Go. The claim rechecks the epoch, reservation and
sealed revision before writing the fence and token. Ambiguous replies retain Go custody.

### Batch projection summary custody

A completed batch-live projection with a landed transcript and no summary may
arm `summary_due_at` in the same conversation commit. A valid numeric
`summary_first_pending_at` at or before projection acceptance retains its
original clock when the due field is missing. Invalid or future pending clocks
use projection acceptance. Existing due clocks remain unchanged; expired creation or pending
clocks do not acquire new debt. Row-level `summary_title_provenance` does not
change `structured.title_provenance` or suppress later derived effects.

When the row has `finalization_job_id`, the projection reads that job in its
transaction before any writes. Matching owner, conversation, positive revision,
completed status, successful terminal outcome, completed fanout and no immutable
BYOK obligation permit storing the internal `summary_projection_finalization`
map with `job_id` and `revision` fields alongside the transcript and debt.
A new job ID or revision restores the finalizer fence. Invalid ID types or
embedded path separators refuse debt admission without aborting projection.
Unbound records
retain the pre-existing projection-debt policy without minting this proof;
canonical orphan completion deliberately supports records without a finalizer.
The ordinary lifecycle, privacy, manual, local-only and summary-budget guards
still apply to both paths.

`SUMMARY_PROJECTION_DEBT_ENABLED` defaults on. False stops new arming and pauses
repair admission through stored proofs while retaining their debt metadata.
Ordinary already-enqueued enrichment continues independently. Re-enabling
restores proof admission only while the other eligibility and age guards pass;
an aged residue requires fresh review, not a clock reset. The independent repair
enablement remains unchanged. Projection adds no new task producer: repair and
normal enrichment share the conversation-keyed outbox and its lease fences.

See [the custody change note](changes/2026-11-18-batch-live-summary-custody.md)
for the failure, read boundary and verification. No historical enrollment or
runtime activation is implied by this contract.

### Dormant batch pull protocol

[Batch pipeline worker](../batch-pipeline-worker.md) defines a separate default-off
pull queue with 64 owner-hash scheduler shards and per-owner ordered result log.
Its [stage profiler](../batch-pipeline-worker.md#stage-profiling-metrics-only) exposes
content-free worker/IO/model and lease wall times, enabled by default in dev;
profiling changes no admission, ordering, model precision or result semantics.
The sync route selects it only with `BATCH_PIPELINE_ENABLED` plus owner
allowlist/percentage; an atomic content-ledger protocol seal prevents a legacy
twin. Admission rollback leaves accepted work draining with 20s heartbeats.
Compute failures retain the ordered head and retry with a 600s backoff cap;
historical dead heads can be redriven by authenticated internal RPC or owner
polling. Privacy-fenced recovery is isolated without clearing deletion fences.
Model VAD ends are cropped to the actual sample buffer, and ASR window clocks
use the integer slice origin. When detected speech has no owned ASR words,
the Parakeet worker retries once on the entire capture, as a single-item batch
with 2s of synthetic silence on each edge (at least 8s total). This removes VAD
cuts and core ownership from the retry; clocks are rebased to the original
capture and synthetic-padding words are excluded. The padded retry must fit
both 120s and the configured padded budget; larger units are retained whole
for fenced legacy recovery, never truncated. Remaining empty ASR is an
observable failure, never silence; safe reason/count diagnostics are specified
in the [worker runtime](../../diarizer/batch_pipeline_runtime.md).
The scheduler quarantines exhausted failures while preserving their audio and
content claim. The default-off, owner-allowlisted fenced legacy recovery path
is defined in [serving settings](../batch-pipeline-serving.md); the worker retry
does not dispatch legacy STT or change its enablement.
Late captures receive 202, retain their original clock and append after the
committed tail; no unsupported 409 or capture-watermark regression occurs.
Conversation projection, deletion, indexes READY and GPU qualification remain
rollout gates. See [serving settings](../batch-pipeline-serving.md).

### Dark batch-worker GPU and compaction boundaries (PR 21674)

Conversation-sized compute runs on dedicated batch GPUs. The shared-live pull
path is retired. `BATCH_PIPELINE_POOL_KIND` accepts `dedicated_batch`, and
`BATCH_PIPELINE_UNIT_SECONDS` bounds worker units independently of durable
conversation identity.

Stored-audio shadow ASR transcribes each bounded audio window and the shared
pyannote final pass diarizes the complete original PCM; word, turn, overlap and
legacy/single-speaker resolution clocks stay on the original timeline.
`TRANSCRIPTION_FINAL_PASS_VAD_COMPACTION_ENABLED`, the optional local VAD
compaction read, served off on every surface and was retired 2026-11-22. The
sync final-pass adapter receives existing words and does not add an STT
request. No Nemotron cascade is routed. WAL pre-STT proof matching is
unchanged; bounded coverage outcome/reason diagnostics now explain
conservative abstention.

### Batch pull shard ownership

`BATCH_SHARD_SPREAD_ENABLED` defaults on. Pullers first acquire a separate,
token-fenced 30-second claim for a control shard using a single conditional
create/update-time write (no transaction retry loop), then verify it in the actual
queue/job transaction. A successful pull (including an owned empty/blocked
visit) releases the claim atomically with its metadata changes. A crashed or
failed pull leaves it for bounded expiry; a resumed old token cannot mutate
the queue after takeover. Claim hints are read-only and never authorize work.
Equal-service shards use a stable hash of the scheduler instance and shard;
virtual service remains the first ordering key, DRR and privacy/cap/job fences
remain authoritative, and a busy fresh shard cannot cause a backfill bypass.
Contention logs use bounded `operation=batch_claim|batch_pull` and
`shard=scheduler_NN` fields. No user or worker IDs are logged. Set
`worker.shardSpreadEnabled=false` in the worker Helm values to restore legacy
selection; the lead owns deployment and live contention qualification.

### Batch projection contention and replay

`BATCH_PIPELINE_READ_ONLY_METRICS_ENABLED=false` is a dark control on integration.
When it and `BATCH_PIPELINE_SERVING_ENABLED=true` are enabled, the authenticated
batch metrics route only refreshes queue gauges on the database executor. It no
longer runs cleanup, enrichment repair, lease recovery, ordered merge or projection
on each scrape. The supervised serving loop and explicit reconcile RPC retain those
obligations, including after admission rollback. Without the serving switch, the
metrics route retains its legacy drain so this control cannot silently remove the
only configured drain. Replica/revision overlap still requires Firestore fences and
owner claims; this control does not serialize the remaining reconcilers.

`BATCH_PIPELINE_PROJECTION_TIMING_ENABLED=false` independently enables static,
content-free `event=batch_projection_phase` start/finish/error logs around read,
assignment, bridge, private playback, enrichment scheduling, accounting, completion
and publication. Durations use the monotonic clock. No owner, segment, conversation,
payload, or exception message is logged. A started phase without its terminal event
helps locate a stalled RPC or process shutdown; it is not a completed latency sample.
First-summary eligibility is permanent and remains independent of batch admission
rollback. Debt repair retains its separate control.
These controls do not bypass predecessor ordering or the all-sibling completion fence.

`BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED=false` is the dark default on every serving role.
Enable it on integration to coalesce concurrent projection per owner using an advisory Redis
NX/300-second token lease with one-second connect/read timeouts. Token-checked release cannot remove a replacement lease; expiry
or Redis unavailability can allow overlap, so Firestore privacy, predecessor ordering and
assignment receipts remain authoritative. No Firestore lookup is added. Both projection and
batch assignment then use the existing bounded five-attempt fresh-transaction contention
retry with jitter, retaining the existing expired-transaction restart. Legacy assignment retains its separate `SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED`
control. No STT or admission path is changed.

With the control enabled, silence persistence can discover another projector's receipt after its initial check. Resume
all post-persist obligations and durable completion; a replay alone is never client completion.
With the contention control on, content-free `action=project outcome=completed|waiting` and
`action=claim outcome=busy|unavailable` logs plus per-sweep completed/waiting/blocked/error summaries distinguish drain progress from contention. Keep
admission paused until accepted-work completion, visible synthetic canary and at least 30 minutes
of correctness sentinels pass. Scaling all integration traffic to one instance is a temporary
capacity tradeoff, not a distributed projection fence (revision overlap remains possible).

## Batch worker admission refusals

For `POST /internal/batch/session-admissions`, workerd returns a closed
`X-Omi-Session-Rejection` tag on rejection. Only HTTP 410 tagged `privacy` or
`deleted` maps an external sync upload to the existing `409 sync_batch_privacy_blocked`
response. A missing or unknown tag on 410, a missing receipt, or an ambiguous
transport failure keeps the upload retryable. Native record custody is unchanged.
Vendor speech evidence ends at the decoded WAV duration, before the minimum
speech check.

For Go session GPU leases, call `POST /internal/batch/compute/authorize` once at
flight admission. Every enforced ASR microbatch and recovery dispatch uses
`POST /internal/batch/compute/recheck` with the same lease identity. A missing
decision holds the work. A recheck cannot authorize an unpaid reservation.
The worker reads the lease language for generation-pinned session WAVs under
`batch-pipeline/<namespace>/session-staging/owners/<sha256(owner)>/<segment>/audio`
and the legacy `sessions/<segment>/audio` suffix.

Deploy workerd with both recheck and authorized GPU defer before Python workers.
Roll back the workers first. A funding hold or missing decision stops ASR. Only
transport and 5xx failures get up to two short recheck retries while the lease
allows. A denial or 404 stops dispatch immediately. Never repeat authorization.

For a live authorized Go `gpu` reservation, `defer` clears the grant and token,
refunds the attempt and retains audio in `pending` without adding a paid call.
The worker passes the policy delay or 60 seconds for a held dispatch. A fresh
claim and grant are required. Initial, ungranted Go deferrals use ordinary
release and keep the claim attempt. Deletion and privacy refusal are terminal
for this dispatch and block both authorized defer and retryable GPU failure.

On a 409 from authorized defer (including older workerd), the worker requests
a retry via `fail` with the same token and no terminal evidence. This consumes
an attempt and uses Go's bounded failure backoff. At the cap it can dead-letter.
The worker logs a failed settlement. An authorized lease left unsettled can
still expire failed and count as paid for platform-funded work.

The Python scheduler's GPU refusals use a durable backoff of 30, 60, 120, 240 then 300
seconds, while honoring longer policy retry delays through 24 hours. Both the
initial admission and the pre-ASR recheck retain those delays. A successful
authorization alone does not reset the streak; a completed worker result does.
Refusals refund the provider attempt and retain audio. Shutdown/GPU-abort refunds
do not increment the streak. Unevaluated authority removes a stale prior allow
and stays BLIND. The worker's explicit metrics registry exposes fixed
`admission_policy_deferred` and `admission_unevaluated_deferred` event counts
only after a fenced defer commits; no identities or dynamic reason labels.

### Dark worker empty-ASR silence disposition

`BATCH_PIPELINE_WORKER_SILENCE_DISPOSITION_ENABLED` defaults to `false` on
worker processes (`worker.workerSilenceDispositionEnabled: false` in the
batch-pipeline-worker Helm chart). After empty ASR and its existing padded
retry, the worker reuses integration's `recovery_disposition.inspect_audio`
strict local Silero VAD and `silence_payload`. Only validated zero-speech
results persist as silence through the normal leased worker commit, with
`words_provider=strict_local_vad`, empty speech spans and zero speech seconds.
No quarantine or external provider dispatch is introduced for those results.
Speech-positive, malformed or unavailable VAD retains the existing empty-ASR
quarantine/multilingual recovery route. Positive ASR with no owned words does
not qualify. The flag does not change admission, integration recovery gates,
or paid-call authorization. Rollback sets the worker flag to `false`.
`batch_worker_silence_disposition` records persisted local silence results;
`omi_fallback_event` records `batch` → `none` / `recovered` at the same boundary.

Private user rollout membership on Cloud Run, listen and pusher uses the shared
[Firestore cohort cache](../runbooks/rollout-cohorts.md). `OMI_ENV_STAGE` selects the
separate dev/prod membership maps in the customer data plane. Cloud Run manifests
omit private UID keys so live env survives a merge; Helm keeps every legacy
allowlist until a separate removal PR after live seed and verification.
OIDC sync tasks and delayed inline sync work await the first/expired cohort read
before selecting lineage routing. Dream pass and model-turn admission, pusher
shadow finalization and
live-demand handovers also warm membership before deciding; warm checks make
zero reads. Live audio archive snapshots each phase decision for an admitted connection
to avoid packet gaps at cache expiry; cohort changes apply to that archive
connection on reconnect. Membership changes do not require a Helm env override. Seed the intended members
in their original environment before deploying the cohort-aware image and its
matching manifest/chart together. Preserve dev absent-lineage allow-all and
the live iMessage policy. Cutover order is seed, verify, switch reads, then
remove env in a separate PR.

### Deterministic batch worker validation disposition

`BATCH_PIPELINE_WORKER_VALIDATION_DISPOSITION_ENABLED` defaults to `true` and
ships on in the worker Helm chart. A Pyannote frame wholly beyond a tiny real
buffer may complete as `silence` only after independent strict local VAD
validates the real PCM, including a partial final window. Other closed worker
validation failures stop GPU retries at attempt one, retain `worker_failure`
stage/reason and enter the existing fenced recovery route. They preserve audio,
privacy generations, accepted paid intents and ordered projection fencing;
the held item does not block later results. Empty ASR on speech and positive
context words outside ownership never establish silence by themselves.
Set `worker.workerValidationDispositionEnabled=false` to restore bounded GPU
retries. Current debt counts only jobs still in `state=quarantined`; historical
quarantine timestamps and counters include subsequently recovered results.
Details: [worker runtime](../../diarizer/batch_pipeline_runtime.md).

The scheduler records `quarantine_diagnostic` on a job when it quarantines the
job. `exception_class` is `lease_expired`, `worker_validation`, or `unknown`.
`stage` is `scheduler` for lease expiry, the closed worker-validation stage for
typed failures, or `unknown`. `worker_reason` is the closed worker-validation
reason when supplied and `unknown` otherwise. `provider_error` and
`artifact_kind` are `unknown` in this writer. Provider and artifact diagnostics
remain in their owning records. Provider STT and artifact repair can quarantine
directly without writing this field. Legacy rows can also omit it.
The diagnostic preserves the last scheduler quarantine after recovery or
requeue. Use the job's current state to count active stock. The diagnostic
carries no authority to retry, settle, or reclaim audio.

### Batch result metadata across deploy units

New source jobs carry `required_result_markers`, a map declared by
`utils/batch_pipeline/result_protocol.py`. Both ordered merge paths validate and
copy that map's registered job fields. `BATCH_RESULT_PROTOCOL_GUARD_ENABLED`
defaults on; false restores legacy copying. Unsupported requirements leave work
ready without appending an ordered result. Missing supported result copies are
recovered from the immutable job and counted; conflicting copies are refused.
See [source reuse rollout and compatibility](../runbooks/sync-source-reuse.md).

### Batch worker artifact IO and fenced publication

The dedicated worker prepares a lane's first fetch/decode before acquiring the
GPU lock, within one shared 1800-admitted-audio-second budget across pump lanes.
Oversize units retain ordinary locked decode. Prepared audio, language and
capture-stream context belong to the exact lease attempt; a replacement attempt
cannot consume an older context. Stop and lost renewal cancel queued preparation
and drain bounded running IO before renewal ends. The waiting-lane watcher is
joined before GPU dispatch; a dispatched bounded chain drains normally.
The lease fence refunds cancelled waiting attempts even after renewal recovers.

The calling thread keeps exclusive ownership of model calls and CUDA quiescence.
After GPU release, the worker renews through encrypted persistence and fenced publication.
Each result must finish writing before publication. Per-unit errors retain retry and recovery.
Fatal CUDA and SIGTERM drain outstanding IO. The shared pool uses
`BATCH_PIPELINE_WORKER_IO_CONCURRENCY=5` (Helm `worker.ioConcurrency`). Set `1` and restart
for serial IO without preparation. Restore the prior image with `3` for the previous overlap.

Retry-to-ready wakeups emit `requeued`. Only worker failures count as `retry`. Fenced completion reports capture seconds for success and silence.
CPU-only strict-VAD shadow measures CPU cost and strict-silent/Pyannote-nonempty disagreements without changing GPU calls, dispositions, wire format or schema.
See the [worker runtime](../../diarizer/batch_pipeline_runtime.md) and [worker contract](../batch-pipeline-worker.md) for rollback.

### Batch upload intake silence

`BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED` defaults on. Python sync intake skips language probes and STT only when strict local Silero VAD finds zero speech spans across a complete unit of up to five seconds.
Longer units, errors, timeouts and `false` follow ordinary admission. Intake stores the worker silence result and retains encrypted audio for 24 hours.
Ordered projection completes all-silent uploads as `expected_silence` with empty memory lists and zero failures. See [replay](changes/2026-12-04-batch-intake-silence.md).

### Batch worker MPS clients

A multi-process worker pod's supervisor starts one NVIDIA MPS control daemon
before spawning its pump processes, which become MPS clients and share the L4
concurrently instead of time-slicing it. `BATCH_PIPELINE_MPS_ENABLED` (default
on; `false` is the kill switch) and `BATCH_PIPELINE_MPS_CLIENT_MEMORY_LIMIT`
(default unset = no cap; e.g. `7G` per client) are worker-only env. A missing
control binary or failed start keeps two workers time-slicing and records the
fallback in the supervisor startup log. With MPS enabled, three workers fail
startup unless the supervisor confirms a valid memory cap. Outputs are unchanged. Rollback:
`kubectl set env deploy/<worker> BATCH_PIPELINE_MPS_ENABLED=false`. Change note:
[2026-12-01 batch worker MPS](./changes/2026-12-01-batch-worker-mps.md).

### Batch worker GPU skips (speech-only diarization, short single speaker)

Two switches decide whether the batch worker runs diarization on the whole
unit. They never change ASR input, words or speech accounting.
`BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED` (on) diarizes the union of
unpadded VAD speech and every emitted word clock, each padded by 1 s, with
nearby regions joined and 0.5 s of zeros between retained pieces; turns map
back to capture clocks. Units that would keep over 80% of their audio
(`reason="kept_over_80pct"`), empty compacted output for a unit with words, and
any compaction or mapping error (`reason="other"`) diarize the full unit and
record `omi_fallback_total{component="vad",from="batch_speech_only_diarization"}`.
`BATCH_PIPELINE_SHORT_SPEECH_SINGLE_ENABLED` is **off** by default: when on,
all speech and words forming one region of at most 2 s (pauses up to 0.5 s
inclusive) take the existing `skipped_single` `SPEAKER_00` result. Enable it
only after a paired prod-revision run qualifies it. Silence units (no VAD
speech) already skip ASR and diarization. Set
`worker.diarizeSpeechOnlyEnabled=false` to restore full-unit diarization.
Details: [worker runtime](../../diarizer/batch_pipeline_runtime.md).

### Independent language-guarded batch recovery

The worker's `unsupported_language` handoff covers unsupported and unknown
language routes; Parakeet never runs on those windows. CPU quarantine recovery
uses Modulate, then at most one independent Soniox async `stt-async-v6` attempt
when Modulate returns valid empty or fails. Shadow recovery preserves the typed
worker reason and uses the same independent route and measured disposition,
without writing transcripts or user usage. This does not change general
prerecorded/PTT routing. No existing exact-window legacy transcript adapter is
available here; a live preview cannot substitute for the transcript of record.

Only two validated empty recognizers and fewer than 512 original 16 kHz samples
(32 ms strict VAD) authorize silence. Zero-VAD guarded windows also require both
recognizers. Unknown VAD, either provider error, a full positive frame, or words
contradicting zero VAD retain custody. Receipts include provider, outcome, word
count (null for unobserved) and original measured VAD seconds; T2 retains the
maximum prior/new measured held value. A later CPU zero cannot erase positive
worker evidence; per-provider receipts still retain their own local measurements.
The retained census also gates silence and saved-silence settlement/replay.
This applies to ordinary recovery, paid redrive, silent-only/terminal operator
disposition and shadow settlement/reaping. A validated saved result supplies its
measurement to the atomic fence; prior positive speech is never cleared by a
later zero. Ordinary VAD-only silence needs a measured zero, and guarded units
cannot bypass independent recovery through the legacy no-provider tools.
The 32 ms boundary is a conservative Silero frame-resolution
proposal supported by synthetic tests, not labeled evidence about held audio.

`BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED` defaults on in code;
explicit deployment overrides still apply. Unsupported-language provider attempts
that exhaust candidates with `empty_validated` enter quarantine `held` for bounded
recovery. Either `worker_failure.reason` or `stt_route.provider_reason` equal to
`unsupported_language` identifies a guarded job. `false` restores immediate
worker `failed_held` and stops new Soniox calls without substituting another
Modulate attempt.
`BATCH_PIPELINE_INDEPENDENT_RECOVERY_MAX_SECONDS` defaults to 60 and can only
lower that hard per-unit cap. Company-funded allowance, privacy, original
ledger and single paid-intent fences apply. Recovery HTTP requests have at most
three attempts with 1s/2s backoff within the existing 120s deadline. A paid
transcription POST retries only an explicit 429 refusal; a transport error or
5xx on that POST is uncertain and remains held. Uploads and reads may retry
transient 429/5xx/transport errors; polls keep the same transcription id.
Credit/authentication refusals and malformed responses do not retry. The result
may register its artifact only under the running epoch-3 Soniox intent
for the language-guarded Modulate recovery route. Legacy multilingual redrive
retains its epoch-2 contract. Both paths require the current privacy generation,
owner and exact intent token; enabling independent recovery does not require the
legacy multilingual flag.

When strict CPU VAD finds no spans in a guarded window longer than the fixed
60-second independent limit, recovery records an `independent_duration_limit`
refusal and enters `failed_held` before any paid start. This stops repeated
downloads and inspections of an impossible prepared intent. Encrypted audio,
worker VAD evidence and the maximum held speech census remain intact; no words,
silence or no-recoverable-speech result is invented. Successful upload siblings
may complete as partial while this audio remains retained for a separately
reviewed recovery plan. The existing paid-redrive tool requires a previously
started intent and cannot adopt this no-spend refusal; the independent duration
limit still applies. This custody change does not transcribe those longer units.
The refusal records the validated WAV duration, checks the same immutable audio
URI, and rechecks the inspector's 0.1-second job-duration tolerance transactionally.
A disabled recovery setting, lower runtime cap or temporary allowance refusal
for an otherwise eligible window keeps its existing retry behavior.

A retained-audio manifest that fails structural validation (not JSON, a
malformed shape, binding mismatch, no references, a reference without its
owner-scoped path or generation, an empty or overlapping slice, or a slice
beyond its source or capture) can never materialize, so a retry rereads the
same bytes. Recovery records an `invalid_retained_manifest` refusal and enters `failed_held` before
any paid start, and the delivery answers 2xx. The unit leaves the recovery
candidate set, so neither a Cloud Tasks retry nor the sweep re-wakes it. The
manifest and its sources stay in place. A changed source digest, a reference
outside the configured buckets, or any other download error keeps its existing
retry behavior.

The Soniox incremental public-rate estimate is $0.000556/20 s or $0.001667/60 s; actual
token-based vendor billing is authoritative. Temporary vendor resources have
best-effort cleanup and may persist to documented 30-day expiry after a crash.

`config/prerecorded_stt.py` owns the Soniox model/key requirement shared by
runtime and deployment validation. The CPU recovery audience requires a bound
`SONIOX_API_KEY` when this path is enabled. A missing key refuses before the
independent claim; it cannot consume that attempt. David approved the existing
secret's production backend-integration binding (lead ruling ce5485), included
here; dev remains unbound. Op1 verifies the live binding and accessor permission
before deployment. Any needed IAM grant requires separate approval. Both
dev/prod CPU recovery manifests and code remain off under ruling 404ca5.
The worker chart also pins `worker.independentLanguageRecoveryEnabled=false`,
keeping the separately deployed reader aligned. The approved config change must
align both controls; no new Soniox credential is exposed to the GPU worker.
The rollout lead owns a 2026-10-26 morning review, then op1 uses an exact-ID
one-unit canary, verifies recovered words or evidenced hold and clean T1/T2/T4,
and expands the approved ten-unit prefix only after lead approval. Keep batch
admission at its approved percentage until the existing ramp gates clear;
report an unactivated path at the morning review rather than silently deferring it.

The serving coordinator awaits Soniox requests and polling outside the shared
sync executor, using the shared async STT client and releasing its semaphore
between requests. Short fenced continuations use the existing executor; no
transaction stays open across the independent provider wait. The private
operator CLI retains a synchronous driver in its own process.

Existing held units require an explicit new `--independent-language --paid-epoch 3`
plan digest. Epoch 1 and any spent Modulate epoch 2 remain immutable evidence;
an automatic Soniox claim forbids another operator Soniox call. Deploy this CPU
role and the operator CLI from the reviewed source, not just the GPU worker.
See [language recovery runbook](../runbooks/batch-language-recovery.md) for costs,
receipts, exact-scope redrive, stop conditions and rollback.

### Sync upload tail GPU priority

The server-only Omi flag `sync_upload_tail_gpu_priority` chooses a stable
owner cohort at admission. `BATCH_PIPELINE_TAIL_PRIORITY_MODE` defaults to
`serve`, so the rule decides who receives the promotion. Set the mode to
`off` to stop new promotions. Eligible work records its arm on the admitted
job. A promoted unit keeps its RECENT admission priority and returns to that
class on ordinary retry or allowance release. See the
[Release readout](changes/2026-11-30-end-unit-priority.md).

At most one unit per original fresh-lane sync upload moves from RECENT to
FRESH. The latest decoded capture end must be within 600 seconds at admission
and no later than the server received the upload. Admission requires the
existing device-bound capture proof and excludes clock repairs and recovery.
The GPU scheduler uses the existing strict classes and per-owner FIFO.

### Dark batch projection follow-ups

`BATCH_PIPELINE_HEAD_PRIORITY_ENABLED` (default `false`) prioritizes a ready
capture-order head within its existing scheduler class using indexed pending-head
and ready FIFO-predecessor queries (independent of backlog depth);
duration and privacy are checked before any splice, so a
head this pool cannot lease leaves FIFO intact. A 64-owner lookup budget bounds
transaction work; it does not limit positions searched within an owner. The
`head_not_found_total` and `head_budget_exhausted_total` counters plus
`predecessor_ready_age_seconds` histogram use only priority/release/namespace
labels. New ready-predecessor indexes must be READY before deploying this code.
`head_parked_total{reason}` counts each pull's visit to an owner queue whose
head it cannot lease (`privacy` or `pool_duration`); the whole FIFO waits behind that head, so a steady rate
names a parked owner. Unit ceilings compare at frame resolution: admitted record
durations are epoch-clock differences, and a frame-exact hour can read
3600.0000005 seconds.
Strict ordered merge remains authoritative; compute remains concurrent per owner.
`BATCH_PIPELINE_ASYNC_PROJECTION_ENABLED` (default `false`) restricts the batch
owner claim to ordered multipart assignment. Persisted receipts then drive
bounded tracked async bridge/playback/enrichment follow-ups, including a
post-playback redirect check for late bridge audio. Each coordinator has a
120-second deadline and at most two seconds for advisory-claim cleanup; timeout
frees the slot and retries the durable receipt on a later sweep. All siblings still need
ready receipts before atomic usage/content/client completion. Both controls
are independent of new admission; rollback reuses the same queues and receipts.
See [projection tail controls](../batch-pipeline-serving.md#dark-projection-tail-controls)
for restart, privacy, ordering and p95 qualification limits. This changes no
client wire fields or live STT ownership rules.


### Paid quarantine recovery request lifetime

Each serving sweep attempts up to `BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE`
candidates across cohorts (default 16, supported range 1–64; malformed values
use 16). Held rows and dispatch errors consume the same budget. The global
query cursor and rotating allowlisted cohorts keep later work discoverable.
Set the value to 1 to restore the former all-admitted dispatch rate. This only
changes discovery throughput: `RecoveryStore.start` still fences paid intent,
and ordered merge still owns per-owner result order.

A quarantined unit with recovery state `held`, `prepared`, or `running` polls
as `processing` with `poll_after_ms: 3000`, including during admission rollback.
Terminal quarantine states such as `failed_held` still report `failed`.
Privacy-blocked polling returns HTTP 409 with `sync_batch_privacy_blocked`,
using the same response as upload.

`BATCH_PIPELINE_RECOVERY_TASKS_ENABLED` defaults to `true`. The 20-second
serving reconciliation loop prepares the existing fenced recovery intent and
queues a named HTTP task on `BATCH_PIPELINE_RECOVERY_TASKS_QUEUE` (falling back
to `SYNC_TASKS_QUEUE` when unset), using `SYNC_TASKS_INVOKER_SA`. Production
integration declares `batch-quarantine-recovery`; the existing backend deploy
action reads its queue settings from the production ops file before the integration revision. It allows 64 concurrent
dispatches, eight dispatches/second and five attempts. This keeps accepted-work
recovery independent of legacy sync queue saturation without changing the paid
intent or provider budget. Dev retains its existing queue. To roll back queue
isolation, clear `BATCH_PIPELINE_RECOVERY_TASKS_QUEUE` on integration; keep
request-based recovery enabled. Queued wakes in either queue remain fenced.
The maintenance leader can also hand recently admitted, still-held units to the same recovery path
oldest first. Set `BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS` (60 seconds to six hours) and admit the account to `recovery_fresh_dispatch` to enable this pass. The optional `BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS` must exceed the fresh window and may extend to the seven-day held expiry, draining older work in batches of one eighth the configured dispatch size; both windows default to off while the ordinary sweep keeps serving other units. Past the catch-up window the sweep parks a dormant `held` unit (`quarantine_parked`), except a language-guarded unit with no recovery attempt, a recovery-enabled policy and staged input that still exists (#27930), which it dispatches, since language recovery is still its path (#28410). `BATCH_PIPELINE_PARKED_LANGUAGE_RECOVERY_ENABLED` (default off) with `_OWNERS` (uids or `*`) or `_UNITS` returns such parked units to `quarantined`/`held` with a fresh held deadline, one eighth of a dispatch pass at a time; see [language recovery](../runbooks/batch-language-recovery.md#parked-never-attempted-units). `BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_ENABLED` (default off) with `_OWNERS` (`sha256(uid)[:12]` tags or `*`) or `_UNITS` and `_MAX_PER_HOUR` (default 200) returns parked, never-attempted non-language `empty_asr` holds to `quarantined`/`held`; see [parked empty_asr recovery](../runbooks/batch-language-recovery.md#parked-non-language-empty_asr-units).

The target is `BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE` (integration's own HTTPS
origin, declared separately from the worker audience in dev and prod) plus
`/v2/batch-pipeline/recover-quarantine`; the audience must be an HTTPS origin.
The handler awaits the sole provider call and result persistence before replying,
so ordinary Cloud Run revision draining sees an active request. Background sweeps
enqueue prepared work or reconcile running artifacts. Any dispatch failure
(including missing configuration or a lost enqueue acknowledgement) falls back
to inline recovery with the same token. The task and inline path race through
the same transactional start fence, so at most one can invoke paid STT. The
shared fallback metric records this degraded inline execution. A disabled
handler host or owner cohort returns retryable HTTP 503, never a successful ack.
Each prepared intent has at most one outstanding wake task. The sweep leases a
wake on the job (`recovery_wake`, default 600 seconds,
`BATCH_PIPELINE_RECOVERY_WAKE_LEASE_SECONDS`) and names the task by intent token
and wake sequence (`-w<seq>`); while the lease is live the sweep reports
`pending` and enqueues nothing. At lease expiry the sweep probes the previous
task (`named_task_exists`, BASIC view): a task still waiting in a saturated queue
keeps its lease, and only an authoritative NotFound mints the next sequence.
Three consecutive failed probes mint one anyway, so a broken probe cannot strand
the intent. A delivery of that same wake that leaves the intent
prepared, or a failed enqueue, re-arms a 120-second wake; a stale delivery never
shortens a newer wake. `0` restores the legacy two-minute wake-name generation on
every sweep. Neither path authorizes a second provider call. Existing privacy, lease, content ownership and intent-token
fences apply to every delivery, including duplicates and admission rollback.

Integration declares a 3,600-second Cloud Run request timeout in both manifests,
above the 1,500-second task dispatch deadline and application path timeout.
Modulate has a 300-second client budget. If the application returns 504,
cancelling the ASGI await does not stop its executor thread: that thread may
still persist the result while its instance survives. A retry adopts the same
`running` token and only reconciles artifacts; it never starts a second paid
call. Ordinary drain protection ends with the request; a timeout followed by
instance death can still leave uncertain work held (including the existing
900-second abandonment fence). This is not permission to reset the token.

Kill switch: set `BATCH_PIPELINE_RECOVERY_TASKS_ENABLED=false` to restore inline
sweeping. Already enqueued tasks still use the same intent fence. No historical
`failed_held` intent is reset. An exceptional instance kill can still leave an
uncertain paid call held; this requires provider result reconciliation or an
explicit new epoch, never blind retry. Do not weaken the quarantine-to-completion
gate or exclude censored held work to hide this residual obligation.

### Projection discovery progress

`BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED` defaults to `true` (kill switch:
`false` restores oldest-100 discovery). Assignment and async follow-ups each
advance their own bounded 100-row keyset scan. Assignment scans pending
results; async follow-ups scan persisted/ready results by default. The cursor
uses `(committed_at, document ID)`, so equal timestamps
and deletion of the cursor row cannot pin a page. End-of-scan wraps to the head;
restart begins at the head without dropping any durable obligations. Follow-ups
launch the whole bounded page before fetching the next one. Discovery order is
only a hint: existing transactional predecessor, privacy, all-sibling readiness,
receipt replay and paid-intent fences remain authoritative.

`BATCH_PIPELINE_PROJECTION_FOLLOWUP_PAGE_ENABLED` defaults to `true`.
Follow-up discovery uses only the persisted/ready result page, plus one job
read per receipt for its pinned policy. It no longer fetches each result twice
after the query. Synchronous receipts are filtered before queueing so they
cannot delay async recovery wakeups. Legacy unpinned policies still use the
existing privacy-aware resolution; execution rechecks policy and receipt
fences. Setting the switch to `false` restores the mixed page and
per-candidate reads. Pagination's separate kill switch still controls rotation.
Pending partial assignments and quarantine-held rows do not enter the finish
page; recovery and repair still return them through pending assignment to
persisted/ready. Unchanged finishable receipts are retried each cycle: a sibling
or destination can unblock them without changing their own result version.
Already-ready siblings in one discovered page share a content-completion
probe for their exact immutable binding. With the default-on
`BATCH_PIPELINE_FOLLOWUP_EARLY_COALESCE_ENABLED`, a duplicate can skip the
read-only session check after a successful same-process, same-page probe.
Its ready receipt and pinned policy must match, the first live deletion and
privacy walk must cover all of its inputs and outputs, and a fresh privacy
token must match the token revision in that walk. The proof expires within
60 seconds. Any uncertainty runs the full check. Set the switch to `false`
to restore the original check order. Persisted rows still finish their own
side effects and probe completion. Failed/cancelled probes clear their marker. Each new
discovery page gets a fresh probe; an older page keeps its marker until its
queued/running rows finish. Priority/owed recovery work bypasses sharing,
including owed rows also found by discovery or woken before their probe. Thus an
unchanged ready row gets a fresh probe each cycle even when its dependency
changed elsewhere. No cooldown or version cache is used. When the existing
quarantine-hold transaction finds a quarantined sibling, it uses its existing
read set to settle all matching ready siblings' discovery hints together.
It verifies their full binding, owner and segment identity before any write;
persisted side effects and receipt payloads are untouched. This prevents ready
siblings leaving discovery one per later pass. The same kill switch restores
single-row hold hints as well as independent completion probes.
With the default-on `BATCH_PIPELINE_PROJECTION_HOLD_UNCHANGED_SKIP_ENABLED`,
the hold leaves an already-ready row with a finite follow-up due stamp
unwritten unless its state, finish clock or backoff step would change, and a
repair of those keeps the stamp: a stamp at or before now is already due and a
later one is a deferral. A sibling hint without a job bound to the upload
makes the precheck take the full path. `false`
restores the unconditional update. With the default-on
`BATCH_PIPELINE_FOLLOWUP_SIBLING_PRECHECK_ENABLED`, a periodically discovered
attempt on a ready async row returns `incomplete` before its session check when
sibling hints show that accounting would stop and the hold would write
nothing. Same-page siblings share one verdict per binding, wakes and owed or
outbox attempts never use it, and the exit seeds no durable due-clock
preimage. While the durable follow-up due clock is active the precheck stands
down, so the full path defers the row from its validated snapshot. `false`
restores the full attempt (#27410).

The execution read origin `task:batch_projection_followup` covers these row
fences and sibling completion scans; candidate discovery runs in its caller's
origin. Measure them separately: reducing candidate reads alone does not
establish a reduction in the execution-origin read counter.

The query reuses the declared prod/dev results composite index:
`projection_state ASC, committed_at ASC, __name__ ASC` in
`database/sync_pipeline_indexes.py` and the generated `firestore.indexes.json`.
No new index or production index mutation is needed.

With accepted-work serving enabled, committed pending/persisted/ready debt is
rediscovered automatically after deployment; no one-time kick is needed for the
page deadlock. `quarantine_held` obligations still require their ordinary fenced
recovery to succeed; pagination neither retries uncertain paid intents nor
resolves genuine held quarantines. Monitor falling pending age/count and durable
content/client completion on the deployed release before expanding admission.



### Terminal batch assignment supersession

When sync assignment raises `SyncAssignmentSuperseded`, the batch projector
persists a ready part receipt with `disposition=superseded` and zero speech usage.
It writes no conversation content and schedules no playback or enrichment for
that part. Multipart and sibling completion still use the ordered cursor and
content ledger; successful parts retain their usage. Completed client results
include `superseded_segments` with zero failures, rather than reporting silence.
A fresh transaction rechecks privacy/deletion fences, immutable binding and
ledger ownership before settlement; a concurrently committed assignment receipt
wins. Account/protection revocation still follows the existing erasure path.


## Batch projection ambiguity custody

The batch generation fence retains unresolved text as a durable quarantined
part receipt and advances the owner watermark only with the final assignment
receipt transaction. Successors can drain while held uploads stay incomplete
and outside completion retention. See [owner repair](../runbooks/batch-projection-repair.md)
for the dry-run operator tool, 15-minute obligation metric, and lead-only recovery.

A walk head refused because its output target is gone takes the same held disposition 24 h after commit, after
the refusal is rechecked in the hold transaction: a racer whose canonical source has settled and can never be
aliased (`canonical_source_unavailable`; a canonical still computing, pending or persisted is waited on) or a
single-part row whose planned output is a deleted conversation (`deleted_target`). It writes no conversation and
keeps the result and audio. `BATCH_PIPELINE_PROJECTION_GONE_TARGET_HEAD_ENABLED=false` restores the wait for new
heads; rows already held stay held. [Change note](changes/2026-12-13-projection-gone-target-head.md).

### Held backlog units whose live target never persisted

Under `require_live_target`, a unit whose named target does not exist raises `live_target_not_persisted`; on the
backfill lane it is held at once and ordinary release needs the target, so the hold can only expire. Only
`scripts/missing_target_release.py` releases such units, one admitted account in time order (it needs
`BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_ENABLED=true`, the owner tag `sha256(uid)[:12]` in `..._OWNERS`, no wildcard,
and one `..._RUN_ID` for the whole pilot, as on the projection service). A released non-record unit 6 h or more old
retries assignment once without the fence (a tombstone or privacy fence still supersedes).
`missing_target_placement_guard` judges the unit and each neighbour it counts alike: it stays held (`placement_*`) near
a deletion (12 h, or of unknown time) or another conversation (120 s), when unclear, on a full read page, or when its
chain holds under `MIN_HOME_WORDS` (150); an unreadable landed neighbour stops the account. Plans only create rows or
extend this run's unedited ones. Rows carry `recovery_run_id` and the historical tier, skip v3 intake, get one title and
summary, and stay `home_hidden` under 150 words. Held receipts store `hold_reason` and `hold_conflict_subtype`. Counter
`omi_batch_pipeline_missing_target_placement_total{outcome}`. Report, titles, undo, pilot: [change
note](changes/2026-12-13-missing-live-target-placement.md).

## Batch empty-ASR custody

Batch projection also isolates recognized non-deletion privacy refusals in a
versioned held ordering receipt. Account/protection/generation/recording fences
and redirect/budget failures cannot strand unrelated later captures. Settlement
reproduces the refusal transactionally and keeps binding, ledger ownership and
predecessor checks; it writes batch control metadata only. Worker results,
audio and part progress stay retained, follow-ups are fenced, and no user
ledger, usage, conversation or derived content is written through a refusal.
Holds remain in the unfinished-obligation age metric. Repair uses the ordinary
fully fenced projector, retains once-only accounting, and never rewinds later
ordering. See [serving](../batch-pipeline-serving.md) for the protocol/repair rules.

`BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED` ships on (set `false` on the
batch worker and CPU recovery roles to roll back). Parakeet output with no
words, or fewer than two alphanumeric characters for at least one second of
measured VAD speech, gets one bounded retry. It prepends the contiguous same
owner/device/privacy-generation predecessor's onset-aware tail when available;
otherwise it starts one second before the first VAD onset. Prefix words never
belong to the current unit. This replaces the existing padded retry rather
than adding a second GPU attempt; the 120-second quantum and dispatch-time
funding checks still apply. Oversize retries go to fenced prerecorded recovery.

An empty result from the independent multilingual recovery cannot terminally
dispose positive-VAD audio while the switch is on, including sub-second
speech. It stays `failed_held` with encrypted audio and the original paid intent
intact; only strict-VAD silence may complete without words. Operator redrive
uses the same boundary. Previously persisted results reconcile without another
provider call. The switch does not enable new batch admission or bypass a
recovery policy, allowance, consent or privacy fence.

`BATCH_PIPELINE_TWO_RECOGNIZER_EMPTY_CLOSE_ENABLED` (default off, read per call
on the CPU recovery roles) narrows that boundary for one case. When Modulate
and the second recovery provider both return a validated empty answer for the
same unit, the unit settles `no_recoverable_speech` with both
`recognizer_receipts` and the existing two-provider or second-chance evidence,
so its upload completes like any other empty result. A provider error, a
refusal, a missing receipt or words from either recognizer keep it
`failed_held`. Language-guarded units keep their own rule, and the
single-recognizer padded-empty path is unchanged. The switch adds no provider
call and needs `BATCH_PIPELINE_TERMINAL_EMPTY_DISPOSITION_ENABLED`; the shadow
lane reports the same outcome. Units already `failed_held` are not revisited.

`BATCH_PIPELINE_LANGUAGE_GUARDED_EMPTY_CLOSE_ENABLED` (default off, read per
call on the CPU recovery roles) is the same rule for language-guarded units
(`unsupported_language`: Parakeet never ran). When Modulate and the
independent Soniox call both return a validated empty answer for a guarded
unit whose strict VAD found speech, the unit settles `no_recoverable_speech`
with both `recognizer_receipts` and the language-guard evidence. The two
switches are independent: neither opens the other's case. The settlement
fence accepts a guarded `no_recoverable_speech` result only while this switch
is on and the job holds both empty receipts, which is the evidence the
operator terminal disposition already requires. A provider error, words, a
missing receipt or a refused Soniox call keep the unit `failed_held`; a
guarded unit above the 60-second independent ceiling is never asked of Soniox,
so it stays held. The sub-threshold silence rule is unchanged. The settlement
counter reports these closes as `language_guarded="true"`,
`result="no_recoverable_speech"`.

Recovery exception boundaries, including the async independent Soniox call,
emit `event=batch_recovery_stage_failure` with bounded stage/reason and the
exception type name only. These intermediate warnings do not imply terminal
failure; another provider may succeed. Logging errors preserve the same
`RecoveryFailure`, and terminal `event=batch_recovery_failure` is unchanged.

Worker recovery/validation handoffs and CPU recovery failure settlements carry
`measured_held_vad_speech_seconds` on the job. This is the validated, unpadded
VAD union, never captured duration or transcript length. A pre-VAD failure
records `null` (unavailable); observers must hold the ramp on unknown evidence
and never interpret it as measured zero. Existing historical units need a
separately approved receipt/redrive; deploying this change does not repair them.
Worker handoffs also carry a separate `worker_vad_receipt` with `version: 1`,
`state: measured`, integer `speech_samples`/`captured_samples`,
`sample_rate_hz: 16000` and `input_uri_sha256` binding the staged input URI.
The lease CAS validates its input, duration and agreement with measured seconds
before storing it. `worker_empty_evidence` retains its existing exact shape.

Migration qualification for these custody/evidence rules is shared across the
Firestore emulator, Postgres and simulator in
`tests/integration/test_recovery_custody_conformance.py` (PL-049/050). Run with
`OMI_REQUIRE_STORE_BACKENDS=all`; a skipped store does not establish parity.
The suite exercises the real scheduler and recovery coordinator with synthetic
provider/audio/artifact boundaries. Postgres customer documents use the existing
harness-only tables; this does not qualify the serving cross-database A4 bridge
or real ASR quality. The emulator proof runner includes these tests.

## Shape-only Parakeet experiment

An optional `PARAKEET_SHAPE_CANARY_FILE` projected ConfigMap selects up to 5%
of managed windowed sessions for a separate internal g2-standard-4 service.
The assignment survives replacement legs. Default/missing/stale/0% leases
route baseline; an identity change drains the old assignment before its next
POST without cancelling accepted work. Companion shape-arm metrics keep
candidate first-text/POST observations separate from fleet measurements.
The [g24 operator packet](../runbooks/parakeet-g24-canary.md) owns the 15-minute
watcher, strict matched-load acceptance, ramp and drain sequence.


## Batch projection drain admission

The deliberate off-only contract applies to
`BATCH_PIPELINE_SERVING_PROJECTION_SWEEP`,
`BATCH_PIPELINE_PROJECTION_STRIPING_ENABLED`, `PROJECTION_DRAIN_CLAIM_AWARE`,
`PROJECTION_DRAIN_PRIVACY_BACKOFF`, and `PROJECTION_PRIVACY_REFUSAL_RESUME`.
Only `off` after trimming whitespace and lowercasing disables these switches.
`false`, `0`, and `no` keep them ON and emit a WARNING:
`only 'off' disables <SWITCH>; value '<v>' keeps it ON`, with the normalized
value. Unset and other values remain ON. This contract is pinned by tests.

`PROJECTION_DRAIN_CLAIM_AWARE` defaults on; only `off` (after trimming and
lowercasing) disables it. Initial
owner-drain admissions use a read-only Redis claim GET and fail open on errors.
Claim-busy re-requests through `again` back off 5–15 seconds; productive
`more=True` continuations retain immediate FIFO progress without the peek.
The advisory claim and transactional ordering fences remain unchanged.

`BATCH_PIPELINE_OWNER_DRAIN_ADMISSION_DIAGNOSTICS` defaults to `1` (on).
`0`, `off`, `false`, or `no`, after trimming/lowercasing, disables it. Read at
projector/drain construction; an env-only revision is the rollback boundary.
It adds only process-memory admission aggregates and summary logs, with no
storage probes or scheduling changes. [Schema, bounds and readback](changes/2026-11-14-owner-drain-admission-diagnostics.md).


### Stale merge head skip (canary)

`BATCH_PIPELINE_MERGE_STALE_HEAD_UID_ALLOWLIST` (comma-separated uids, default
empty) is read on every ordered-merge commit. A listed owner whose strict head
is starved skips the bounded head wait. Starved means admitted at least 1,800 s
ago and waiting that long for a lease: `ready` or `retry` with `available_at` at
least 1,800 s in the past (lease-ending paths reset `lease_until` to 0 and stamp
`available_at`), or `leased` with `lease_until` at least 1,800 s in the past. The skip commits the row an expired wait would commit (the
owner's earliest ready pending row) only when that row is a native record unit
whose earlier binding units are settled, and when every pending row captured
before it is starved. The transaction reads at most 129 pending rows; a longer
backlog keeps the wait. Head wait off, unlisted owners and refused skips keep
the ordinary wait, with no early hold or fallback. A skip is logged as
`event=batch_merge outcome=stale_head_skip` and never sets `head_wait_bypass`.
Writers without this code keep the wait.
[Change note](changes/2026-11-18-merge-stale-head-skip.md).

### Fresh ambient scheduling

[Ambient ASR](changes/2026-12-16-fresh-ambient.md) uses idle capacity above 15 min.
Fresh head waits cap at 10 s.

### Head wait: retry timer and gone-head skip (per-account rules)

Both are parts of Omi flag store rule `commit_wake`, read per owner on every
ordered-merge commit (`config/reliability_experiments.py`,
`merge_wait.timer_on` and `merge_wait.skip_on`); no rule or an inactive rule
is off, and the head wait itself is unchanged. The serving scans' pace has a
rule of its own, `batch_scan_pace`, which is one switch for every account.

Retry timer: a commit attempt refused only because a ready row is still
inside the head wait leaves the instant that wait ends
(`OrderedMerge.wait_due`). The GPU pump sets one in-memory timer per owner
(at most 4,096) and drains the owner again one to three seconds after that
instant (timers are spread, and at most two timer drains run at once in a
process). A timer drain that fails is tried again after 2 s and after 5 s more,
and a drain that failed after publication gets the same timer two seconds
later. An owner held at the projection depth gets no timer: maintenance
re-offers it every pass, and the pass that finds it no longer held sets one.
The commit rule is the same, so the log is what it would have been. A lost
timer leaves the owner to ready discovery.

Gone-head skip: a ready row commits without the head wait when every
pending row captured before it is gone. Gone means `dead`; or `ready` / `retry`
with `available_at` later than now plus the head wait; or admitted at least
86,400 s ago (`MERGE_GONE_HEAD_SECONDS`), still without a result, and also that
long on its own clock: a `ready` or `retry` row due that long ago
(`available_at`), a `leased` row whose lease expired that long ago. Old
admission alone never makes such a row gone. A row `leased` with a live lease,
`provider_running` or `privacy_blocked` is never gone, and neither is a
`vendor_held` row whose `vendor_hold.redrive_at` falls within the wait or is
missing, or a `provider_pending` row made eligible within the last day. The
stale-head canary (`BATCH_PIPELINE_MERGE_STALE_HEAD_UID_ALLOWLIST`) takes
precedence for its listed owners, who commit through it and carry no
`gone_head_skip`. The rows ahead are
read once outside the commit transaction (the owner's
33 earliest pending rows on the strict path, the 32-row fresh probe page on the
fresh-first path; a longer backlog keeps the wait) and each passed row is read
again inside it, so the commit locks only those rows and never the owner's
units still in flight. The committed result row carries
`gone_head_skip: true` and never `head_wait_bypass`; the passed rows append
later as `late_capture`, as after an expired wait. Units of one sealed native
recording still commit in order, and head wait off keeps strict order. A skip
is logged as `event=batch_merge outcome=gone_head_skip` with `head_state` and
`reason` (`dead`, `not_due`, `aged`).
[Change note](changes/2026-12-01-merge-wait-timer-and-gone-head-skip.md).

### Fresh class for new audio

The sync lane and admitted priority still determine identity, spending and
enrichment binding. A qualifying phone upload within the ten-minute fresh
bar now enters FRESH even above 600 waiting units. On mixed uploads only
the qualifying units move up. See the [unit-end rule](./changes/2026-12-03-fresh-class-units-of-older-uploads.md).
Retries keep a FRESH promotion when `fresh_capture` is true. Turning
`BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED` off restores the legacy
per-owner experiment, its 600-unit pause and first-wait-only promotion.
Vendor work, automatic releases, repair redrives and held combinations
remain outside the promotion.

Trusted ambient units older than 900 s at admission join DEEP. The worker
must drain FRESH and RECENT work before starting a DEEP pull. A busy
higher shard also prevents that pull. The provider backlog meter checks
the fleet's FRESH ready count before every debit, including prepaid credit.
See the [ambient controls and queries](changes/2026-12-16-fresh-ambient.md).
The promotion counter is `omi_batch_pipeline_fresh_class_promotions_total`.
See the [change note](./changes/2026-12-01-fresh-class-for-new-audio.md).

### Protected capture share

After 32 FRESH leases, one unreserved [turn](changes/2026-12-16-recent-service.md)
goes to RECENT alone in idle-only mode or to the protected RECENT/DEEP rotation
when active. Otherwise FRESH stays first. `BATCH_PIPELINE_PROTECTED_SHARE_ENABLED`
defaults off. Only true/1/on/yes enables protected retry discovery and, outside
idle-only mode, protected selection.

`BATCH_PIPELINE_PROTECTED_SHARE_PERCENT` defaults to 25 (integer 1–100; retry discovery reserves at most 50; invalid
uses 25). That fraction of non-FRESH slots can select a capture whose immutable `capture_at + duration_seconds`
is at most 7,200 s old, inclusive, and is not in the future or marked untrusted.
Residual slots alternate RECENT/DEEP preference at allocation and serve in
bounded batches, sharing owner duration DRR credit. Eligibility is rechecked at lease. Holds never grant protected
compute permission. Retry discovery uses a bounded indexed capture-clock page
and retains an oldest-due page. Stored priority, merge freshness, admission and
capture clocks do not change.

The [protected-share change note](changes/2026-11-16-protected-share.md)
records query/claim budgets, metrics, mixed-version behavior and Release-owned
activation prerequisites for backend Serving maintenance/recover, CPU serving
and GPU workers. Every composite must be READY before enabling on any role.
Activation needs a separate lead ruling with synthetic-load evidence and does
not ride the allowance-parking roll. Release starts with one GPU and one CPU
serving/maintenance process, then backend maintenance and the remaining CPU/GPU
processes after a clean one-hour window; review by 2026-11-23. FRESH service/age,
both residual classes, held/privacy exclusion and discovery/claim budgets must
stay clean; see the change note for the complete ramp and rollback. Lease
urgency alone does not establish a two-hour
transcript/projection/composition outcome.

### Batch vendor VAD slicing

`BATCH_VENDOR_VAD_SLICING_ENABLED` defaults on. Set it to `0` to send full PCM on new attempts.
Only ordinary `unsupported_language` Soniox and Modulate units longer than five seconds use
the union of strict speech spans padded by 4,000 samples per side at 16 kHz. The existing
speech floor still runs first. The encrypted result keeps original clocks and acoustic evidence.
`provider_intent.attempt_vad.sent` records sliced seconds for settlement, including redelivery.
An absent field means the original duration for a vendor call. Local skips remain unbilled.

### Batch vendor overflow priorities

Since 2026-11-30 (SCA-5986) overflow follows one rule for every stamped recording: inside the
vendor-routing cohort, a GPU unit that has waited past `BATCH_VENDOR_OVERFLOW_ENTER_SECONDS` moves to
a vendor, oldest first and whatever its priority, only into a free fleet-wide vendor in-flight slot
(`max_in_flight` in `BATCH_VENDOR_HEALTH_THRESHOLDS`). `BATCH_VENDOR_OVERFLOW_ENABLED` remains the
kill switch. So RECENT and DEEP units that carry the stamp reach a vendor through the pump; only the
legacy-sync capacity fallback and the upload gate below are tied to one priority class at a time (the
fallback to FRESH).

`BATCH_VENDOR_OVERFLOW_PRIORITIES` is read only by the backend-sync upload gate (SCA-5315, restored
2026-11-30): a FRESH-lane upload admitted there is not stamped; while its priority class reads
saturated it starts on a vendor at admission and waits in `provider_pending` for a slot. The gate and
the capacity fallback read saturation from the same `BATCH_VENDOR_OVERFLOW_ENTER_SECONDS` (on at that
backlog age with `BATCH_VENDOR_OVERFLOW_MIN_READY_UNITS` waiting, off below half of each).

| Setting | Code default | Production (target until applied, 2026-12-01) |
| --- | --- | --- |
| `BATCH_VENDOR_OVERFLOW_ENTER_SECONDS` | 1200 | 600 |
| `max_in_flight`, Modulate | 16 | 64 |
| `max_in_flight`, Soniox | 6 | 20 |

The production values are set on backend-sync, backend-sync-backfill and backend-integration
and pinned by `tests/unit/test_batch_vendor_route_table_prod.py`.
Admission writes a unit's due time from the enter seconds, so a unit stamped under an older value
keeps it. See the
[change note](changes/2026-12-01-batch-vendor-overflow-ten-minutes.md).
See the [capacity runbook](../runbooks/batch-vendor-routing-capacity.md#overflow-when-the-gpu-floor-is-full).

### Server-held backfill custody

`GO_BATCH_BACKFILL_ROUTE=on` opts eligible dark external owners into Go enrollment
for sealed cap holds and already stored pendant work. All other values are off.
The protected Step 0 path has no content journal. Existing external Go pins
already route cap holds. The switch does not grant journal transport access.

Use workerd migration 014 and compatible workers before enabling. Journal
admissions require the production namespace and the same immediately erasable
batch bucket. The edge registers each possible audio object before sending,
bounds the owner proof by the reader and work leases, and submits
`journal_bucket`, `journal_claim` and per-chunk `journal_generation`. The claim
token is transient. Session binding separates generations. Dispatch and publication
check the original generation even after rollback.

The owner-authenticated `GET /internal/batch/session-backfill/{content}` reads
only committed external manifests. The content is the original work ID or the
hold-derived hash. A lost response can be recovered without decoding a new
manifest. Cap chunks carry `hold_content`, `hold_period` and optional
`hold_release` (trial or conversion). Only the inserting hold owns the usage.
A complete projection for the matching handle permits one transaction to
debit the funded period, retire the reservation and mark the hold. Erasure
follows commit. Missing, cancelled, partial or unreadable results retain audio.
Turn off the edge flag to stop enrollment. Keep the receipt reader and generation
checks available until every accepted obligation has settled.
