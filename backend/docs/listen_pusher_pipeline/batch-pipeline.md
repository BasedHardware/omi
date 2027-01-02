# Batch pipeline

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

## Batch vendor preference

`BATCH_VENDOR_PAID_SONIOX_FIRST_ENABLED` defaults on. Within the vendor cohort, a current paid plan
(including trials and cancelled plans still in period) prefers healthy, primary-capable Soniox when
Parakeet cannot serve the language. Admission uses the subscription from the existing authorization.
The preference requires a catalog paid plan, explicit active, trialing or inactive status and an open
paid period. A promo grant alone or a legacy row missing status keeps the base route.
Free or unknown owners and the literal value `false` keep upload table order and native defaults
(Modulate for unsupported declarations except Hebrew, with explicit Finish retaining its own policy).
GPU routing and provider-stage retry limits are unchanged. See the [rollout and rollback](changes/2026-12-28-paid-soniox-first.md).

## Dev GPU feed replay

The isolated [Go feeder](../../../backend-go/internal/gpufeed/README.md) sends one to eight units per [private socket flight](../../../backend-go/internal/adapters/gpuipc/README.md).
The worker calls `process_batch` once per flight, returning dispositions in request order. Flight size does not affect the model window limit.
Replay preserves production admission and serving settings.

The dedicated worker reads `BATCH_PIPELINE_WORDS_PROVIDER` (default `parakeet`).
The Cohere release sets it to `cohere2` with `BATCH_PIPELINE_COHERE2_VLLM_URL` fixed to
`http://127.0.0.1:8000/v1/audio/transcriptions`. The server starts before the three MPS pumps.
Each pump has depth 3 and sends up to four simultaneous VAD windows by default
(`BATCH_PIPELINE_COHERE2_CONCURRENCY` accepts 4 or 16). Each window covers 90 seconds
plus up to 5 seconds of context on each side, with at most 800 padded seconds per batch.
The checked image carries the pinned vLLM snapshot. The PyAnnote runtime downloads
the same pinned community-1 revision as Parakeet. Without the URL, isolated reference
runs need the prewarmed Transformers checkpoint and its separate CTC tokenizer.
The worker accepts speech only for a frozen
`ja`, `ko`, `zh`, `ar` or `vi` route. Auto decoding preserves language switches.
Zero sample-rounded VAD speech never reaches the recognizer. Positive speech with
missing or incomplete word alignment cannot publish a partial transcript.
See the [qualification note](changes/2026-12-30-cohere2-worker.md).

## Batch final pass binding

`BATCH_FINAL_PASS_ENABLED` defaults on; production binds it explicitly on Cloud
Run backend/sync/sync-backfill/integration and via the shared ConfigMap on GKE
backend-listen/Pusher and installed sync workers. Direct and queued final passes
share one conversation/unit-membership obligation; direct terminal settlement
follows canonical persistence. Live or closed claims permit manual overlays but
no second automatic pass. See the [serving and rollback contract](../runbooks/batch-conversation-speakers.md#rollback-on-every-serving-runtime).

Prerecorded Modulate STT/LID and Parakeet v1/v2 POSTs count attempted audio bytes
in `omi_prerecorded_vendor_payload_bytes_total` by fixed provider/endpoint.
Each retry counts. Breaker refusals add nothing. The metric excludes audio, URLs
and user/job IDs. Both routine STT `*_prerecorded_from_bytes bytes_len` logs use
DEBUG. Errors and outcome metrics are unchanged. See [sync egress attribution](../runbooks/sync-egress-attribution.md).

## Pre-recorded Modulate credit-refusal failover

`PRERECORDED_SONIOX_FAILOVER_ENABLED` defaults to `true` and is explicit on every
pre-recorded runtime co-host. Only a typed Modulate credit/quota refusal or open
Modulate breaker triggers one retry of the same WAV via the Soniox batch client.
Soniox must support the resolved language hint (or `multi` auto-detection).
Audio duration must be positive and at most two hours. Modulate behavior is unchanged
for empty transcripts, client or validation errors, plain rate limits, other transient
errors and POST timeouts with unknown billing state. A Soniox 429 returns the original
Modulate failure class without further failover. Successful fallback reports `provider=modulate,to=soniox,outcome=recovered`;
failure reports `exhausted`; both use `component=stt_prerecorded` with the bounded
`provider_budget_exhausted` or `circuit_open` reason. Soniox audio seconds
use `omi_prerecorded_vendor_audio_seconds_total{provider=soniox}`.

Held-piece recovery and prompt-verification coordinators keep their single-provider attempt budgets. A failed Modulate POST blocks failover even after a later credit refusal. Direct auth/client refusals block failover, but local open-breaker refusals allow it as above.

Roll back with `PRERECORDED_SONIOX_FAILOVER_ENABLED=false` on all co-hosts.
This adds no Deepgram route or ordinary `soniox` pre-recorded model token.

### Flagged shared batch diarization

Production stage B binds authoritative diarization for the private `transcription-final-pass` cohort on backend, backend-sync,
backend-sync-backfill and pusher through the shared Gateway `/diarizer-batch` prefix. Sync is enabled from B onward; A disables both sync
and live authoritative promotion. Offline/backfill recordings bypass pusher shadow admission, so acceptance checks the sync pipeline output.
Exact env stages, caps, acceptance gates and rollback: [batch cohort ramp](../diarizer-batch-cohort.md).

`TRANSCRIPTION_FINAL_PASS_DIARIZER=legacy` preserves the shadow and sync paths. `pyannote_shadow` admits the private
`transcription-final-pass` cohort or `TRANSCRIPTION_FINAL_PASS_PERCENT`; the old UID env list is a migration fallback only.
`TRANSCRIPTION_FINAL_PASS_BACKEND` selects `pyannote` (default), `legacy_ahc`, or the contract-compatible `nemotron` HTTP adapter, which
needs its own serving endpoint and qualification.

The shadow worker reuses the decoded registered PCM with exact silence padding between capture chunks; it sends no second storage download.
Turns, overlaps, centroid evidence, embedding-space identity and provider version travel through one `DiarizationResult`. Community-1
exclusive turns determine each word by maximum overlap; midpoint breaks a tie and gaps abstain. Centroids use the same pinned WeSpeaker v2
space as enrollments; incompatible spaces abstain from naming. The roster builder preserves person entitlements. Public provenance uses
`speaker_label_provenance.project_source`.

A sufficiently covered AHC result with exactly one evidenced voice skips pyannote and uses the same assignment/naming stage; missing/partial
evidence never qualifies. Old shadow V1 comparisons remain in `transcription_shadow_results/v1`; v2 scalar outcomes/comparisons are
separate. No private text or vectors enter metrics.

`TRANSCRIPTION_FINAL_PASS_SYNC_ENABLED=false` independently gates sync/WAL cutover. When enabled for the same cohort, sync reuses its
matching/storage WAV download and passes absolute provider word clocks through the same triage, diarizer and naming seam. It returns the
legacy first-word origin; sync intake adds the first word's offset back, so persisted segments use the VAD file's `started_at` origin and
two-decimal clocks. Failure retains legacy matching; manual owner reservations remain authoritative. Live matching keeps its clip policy.

`TRANSCRIPTION_FINAL_PASS_AUTHORITATIVE=false` independently gates record replacement. Promotion requires complete audio and a current
completed, unlocked conversation revision. A transaction rechecks rollout, deletion and revision, verifies segment correspondence, and
changes only speaker fields on stored segments. Manual receipts resolve to the retained IDs; person edits and either direction of a bare
legacy `is_user` disagreement are protected. Conflicting speakers within a stored segment, unsafe mappings, translation materializations and
app/note derived references block promotion. The encryption boundary protects the write. It does not rerun downstream memory or summary
jobs; qualify that integration before enablement.

Deploy the additive diarizer image first, then a separate batch Helm release (`batch_main:app`, `DIARIZATION_V2_ENABLED=true`) on its own
GPUs, then backend and pusher with all cutover flags off, then a separately reviewed cohort flag PR. `/v2/diarization` is reached only
through the internal Gateway `/diarizer-batch` prefix. Production batch runs on the dedicated tainted T4 `diarizer-batch-pool`; verify
caller reachability and the per-pod Prometheus queue scrape and adapter rule before ramping. Install/metric/cohort gates:
`scripts/diarization_eval/batch_install.md`; routing: `scripts/diarization_eval/capacity.md`; scorer: `scripts/diarization_eval/README.md`;
warm on-demand Deployment: [Spot T4 apply packet](../runbooks/diarizer-batch-spot.md). Rollback: disable authoritative/sync flags first, set
mode to `legacy`, then restore previous backend and diarizer image digests if needed.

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

Under `to_go`, `go` or `to_python`, Python may finish native `record_pending` reservations for protected and external
(`go_batch_external=true`) owners, even after the percentage closes. Admission checks the owner, conversation, privacy generation, canonical
record identity and current seal, then claims the ledger with the jobs; partial pages also check the parent ledger. Under `go` and
`to_python`, only native results may append to the Python log. Ordinary sync and WAL fences remain in force. During `to_python`, ordinary
Python admission and merge wait for sealed handback to complete.

Protected owners require the allowlist and `GO_BATCH_NATIVE_RECORD_ROUTE=on`. `GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE=on` admits fresh sealed
GPU captures in the external sync bucket. Before external cohort checks the caller waits up to 1.25 seconds for a shared control refresh. Neither path may use an expired grant. With
`GO_BATCH_SESSION_NATIVE_RECORD=on`, live-only owners can enroll on their first claim after an authenticated native readiness probe; the
pin, privacy marker and sealed claim commit together. BYOK requires validated registration and matching active funding. Switch off to stop
new claims, but keep status available for marked jobs. A single request rejected with `503 epoch_sealed` hands back. Ambiguous replies
retain Go custody.

Presence of `retained_without_transcription_at`, including null or false, stops Python Record admission and fallback. Pushd checks existing
token transactions. Native publication and summary recheck the conversation; Finish, GPU grants and summary dispatch share the Postgres
retention fence. Storage may still accept audio between checks. Late uploads keep receipts. Python rechecks retention through dispatch and
projection. [Drain before tagging](../runbooks/retain-closed-captures.md#python-dispatch-drain).

### Batch projection summary custody

A completed batch-live projection with a landed transcript and no summary may arm `summary_due_at` in the same conversation commit. A valid
numeric `summary_first_pending_at` at or before projection acceptance retains its clock when the due field is missing; invalid or future
pending clocks use projection acceptance. Existing due clocks remain unchanged; expired clocks do not acquire new debt. Row-level
`summary_title_provenance` does not change `structured.title_provenance`.

When the row has `finalization_job_id`, the projection reads that job in its transaction before any writes. Matching owner, conversation,
positive revision, completed status, successful terminal outcome, completed fanout and no immutable BYOK obligation permit storing the
internal `summary_projection_finalization` map (`job_id`, `revision`) alongside the transcript and debt. A new job ID or revision restores
the finalizer fence. Invalid ID types or embedded path separators refuse debt admission without aborting projection. Unbound records keep
the projection-debt policy without minting this proof. Lifecycle, privacy, manual, local-only and summary-budget guards apply to both paths.

`SUMMARY_PROJECTION_DEBT_ENABLED` defaults on. False stops new arming and pauses repair admission through stored proofs while retaining
their debt metadata; already-enqueued enrichment continues. Re-enabling restores proof admission only while the other eligibility and age
guards pass; an aged residue requires fresh review, not a clock reset. Projection adds no task producer: repair and enrichment share the
conversation-keyed outbox and its lease fences. See [the custody change note](changes/2026-11-18-batch-live-summary-custody.md).

### Dormant batch pull protocol

`BATCH_PIPELINE_PYTHON_SCHEDULER_ENABLED=false` (restart-only, default true) runs only Go GPU flights: [activation and rollback](changes/2026-12-17-go-only-gpu-worker.md).

[Batch pipeline worker](../batch-pipeline-worker.md) defines a separate default-off pull queue with 64 owner-hash scheduler shards and
per-owner ordered result log. Its [stage profiler](../batch-pipeline-worker.md#stage-profiling-metrics-only) exposes content-free wall times
only. The sync route selects the queue only with `BATCH_PIPELINE_ENABLED` plus owner allowlist/percentage; an atomic content-ledger protocol
seal prevents a legacy twin. Admission rollback leaves accepted work draining with 20s heartbeats. Compute failures retain the ordered head
and retry with a 600s backoff cap; historical dead heads can be redriven by authenticated internal RPC or owner polling. Privacy-fenced
recovery is isolated without clearing deletion fences.

Model VAD ends are cropped to the actual sample buffer, and ASR window clocks use the integer slice origin. When detected speech has no
owned ASR words, the Parakeet worker retries once on the entire capture, as a single-item batch with 2s of synthetic silence on each edge
(at least 8s total); clocks are rebased and synthetic-padding words are excluded. The padded retry must fit both 120s and the configured
padded budget; larger units are retained whole for fenced legacy recovery, never truncated. Remaining empty ASR is an observable failure,
never silence ([worker runtime](../../diarizer/batch_pipeline_runtime.md)). The scheduler quarantines exhausted failures while preserving
their audio and content claim; [serving settings](../batch-pipeline-serving.md) own the default-off legacy recovery path. Late captures
receive 202, retain their original clock and append after the committed tail; no unsupported 409 or capture-watermark regression occurs.

### Dark batch-worker GPU and compaction boundaries (PR 21674)

Conversation-sized compute runs on dedicated batch GPUs. The shared-live pull
path is retired. `BATCH_PIPELINE_POOL_KIND` accepts `dedicated_batch`, and
`BATCH_PIPELINE_UNIT_SECONDS` bounds worker units independently of durable
conversation identity.

Stored-audio shadow ASR transcribes each bounded audio window and the shared
pyannote final pass diarizes the complete original PCM; word, turn, overlap and
legacy/single-speaker resolution clocks stay on the original timeline.
The sync final-pass adapter receives existing words and does not add an STT
request. No Nemotron cascade is routed. See
[retired VAD compaction](changes/2026-12-23-final-pass-vad-compaction-retired.md).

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

`BATCH_PIPELINE_READ_ONLY_METRICS_ENABLED=false` is a dark control on integration. When it and `BATCH_PIPELINE_SERVING_ENABLED=true` are
enabled, the authenticated batch metrics route only refreshes queue gauges on the database executor; the supervised serving loop and
explicit reconcile RPC own cleanup, repair, lease recovery, merge and projection, including after admission rollback. Without the serving
switch the metrics route retains its legacy drain. Replica/revision overlap still requires Firestore fences and owner claims.

`BATCH_PIPELINE_PROJECTION_TIMING_ENABLED=false` independently enables content-free `event=batch_projection_phase` start/finish/error logs
per projection phase on the monotonic clock. No owner, segment, conversation, payload, or exception message is logged. A started phase
without its terminal event helps locate a stalled RPC; it is not a completed latency sample. First-summary eligibility and debt repair stay
independent of batch admission rollback. These controls do not bypass predecessor ordering or the all-sibling completion fence.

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

HTTP 422 adds an optional, fixed `X-Omi-Session-Rejection-Detail` for
[diagnostics](changes/2026-12-19-go-session-422.md). Sync still returns 503
with `Retry-After: 30`.

For Go session GPU leases, call `POST /internal/batch/compute/authorize` once at flight admission. Every enforced ASR microbatch and
recovery dispatch uses `POST /internal/batch/compute/recheck` with the same lease identity. A missing decision holds the work, and a recheck
cannot authorize an unpaid reservation. The worker reads the lease language for generation-pinned session WAVs under
`batch-pipeline/<namespace>/session-staging/owners/<sha256(owner)>/<segment>/audio` and the legacy `sessions/<segment>/audio` suffix.

Deploy workerd with both recheck and authorized GPU defer before Python workers. Roll back the workers first. A funding hold or missing
decision stops ASR. Only transport and 5xx failures get up to two short recheck retries while the lease allows. A denial or 404 stops
dispatch immediately. Never repeat authorization.

For a live authorized Go `gpu` reservation, `defer` clears the grant and token, refunds the attempt and retains audio in `pending` without
adding a paid call. The worker passes the policy delay or 60 seconds for a held dispatch, and a fresh claim and grant are required. Initial,
ungranted Go deferrals use ordinary release and keep the claim attempt. Deletion and privacy refusal are terminal for this dispatch and
block both authorized defer and retryable GPU failure.

On a 409 from authorized defer (including older workerd), the worker requests a retry via `fail` with the same token and no terminal
evidence. This consumes an attempt and uses Go's bounded failure backoff; at the cap it can dead-letter. An authorized lease left unsettled
can still expire failed and count as paid for platform-funded work.

The Python scheduler's GPU refusals use a durable backoff of 30, 60, 120, 240 then 300 seconds, while honoring longer policy retry delays
through 24 hours. A completed worker result resets the streak; a successful authorization alone does not. Refusals refund the provider
attempt and retain audio. Unevaluated authority removes a stale prior allow and stays BLIND. `admission_policy_deferred` and
`admission_unevaluated_deferred` count only after a fenced defer commits.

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
[Firestore cohort cache](../runbooks/rollout-cohorts.md). `OMI_ENV_STAGE` selects the separate dev/prod membership maps in the customer data
plane. Cloud Run manifests omit private UID keys so live env survives a merge; Helm keeps every legacy allowlist until a separate removal
PR. OIDC sync tasks, delayed inline sync work, Dream pass and model-turn admission, pusher shadow finalization and live-demand handovers
await the cohort read before deciding; warm checks make zero reads. Live audio archive admission is snapshotted per connection. Preserve dev
absent-lineage allow-all and the live iMessage policy. Cutover order is seed, verify, switch reads, then remove env in a separate PR.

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

The worker prepares a lane's first fetch/decode before acquiring the GPU lock, within one shared 1800-admitted-audio-second budget across
pump lanes; oversize units keep locked decode. Prepared audio, language and capture-stream context belong to the exact lease attempt; a
replacement attempt cannot consume an older context. Stop and lost renewal cancel queued preparation and drain bounded running IO before
renewal ends. The lease fence refunds cancelled waiting attempts even after renewal recovers.

The calling thread keeps exclusive ownership of model calls and CUDA quiescence. After GPU release, the worker renews through encrypted
persistence and fenced publication. Each result must finish writing before publication. Per-unit errors retain retry and recovery. Fatal
CUDA and SIGTERM drain outstanding IO. The shared pool uses `BATCH_PIPELINE_WORKER_IO_CONCURRENCY=5` (Helm `worker.ioConcurrency`). Use `1`
and restart for serial IO without preparation, or restore the prior image with `3` for the previous overlap.

Retry-to-ready wakeups emit `requeued`. Only worker failures count as `retry`. Fenced completion reports capture seconds for success and
silence. The CPU-only strict-VAD shadow never changes GPU calls, dispositions, wire format or schema. See the [worker
runtime](../../diarizer/batch_pipeline_runtime.md) and [worker contract](../batch-pipeline-worker.md) for rollback.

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

Unsupported and unknown language routes hand off as `unsupported_language`; Parakeet never runs on those windows. CPU quarantine recovery
uses Modulate, then at most one independent Soniox async `stt-async-v6` attempt when Modulate returns valid empty or fails. Shadow recovery
uses the same route and measured disposition without writing transcripts or user usage. General prerecorded/PTT routing is unchanged, and a
live preview cannot substitute for the transcript of record. The [language recovery runbook](../runbooks/batch-language-recovery.md) owns
receipts, costs, the exact-scope redrive, stop conditions and rollback.

- **Silence evidence.** Only two validated empty recognizers and fewer than 512 original 16 kHz samples (32 ms strict VAD) authorize
  silence. Zero-VAD guarded windows also require both recognizers. Unknown VAD, either provider error, a full positive frame, or words
  contradicting zero VAD retain custody. Receipts include provider, outcome, word count (null for unobserved) and original measured VAD
  seconds; T2 retains the maximum prior/new held value, so a later CPU zero cannot erase positive worker evidence. This census gates
  ordinary recovery, paid redrive, operator disposition, saved-silence replay and shadow settlement/reaping. Guarded units cannot bypass
  independent recovery through the legacy no-provider tools.
- **Switch.** `BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED` defaults on in code; explicit deployment overrides still apply, and
  both dev/prod CPU recovery manifests are off under ruling 404ca5. The worker chart pins `worker.independentLanguageRecoveryEnabled=false`;
  an approved config change must align both controls ([rollout note](changes/2026-12-18-independent-language-recovery-rollout.md)). Provider
  attempts that exhaust candidates with `empty_validated` enter quarantine `held`. Either `worker_failure.reason` or
  `stt_route.provider_reason` equal to `unsupported_language` identifies a guarded job. `false` restores immediate worker `failed_held` and
  stops new Soniox calls without substituting another Modulate attempt.
- **Spend.** `BATCH_PIPELINE_INDEPENDENT_RECOVERY_MAX_SECONDS` defaults to 60 and can only lower that hard per-unit cap. Company-funded
  allowance, privacy, original ledger and single paid-intent fences apply. Recovery HTTP requests have at most three attempts with 1s/2s
  backoff within the 120s deadline. A paid transcription POST retries only an explicit 429 refusal; a transport error or 5xx on it is
  uncertain and remains held. Uploads and reads may retry transient 429/5xx/transport errors; polls keep the same transcription id.
  Credit/authentication refusals and malformed responses do not retry.
- **Epochs.** The result may register its artifact only under the running epoch-3 Soniox intent for the guarded Modulate route; legacy
  multilingual redrive retains its epoch-2 contract. Both require the current privacy generation, owner and exact intent token. Existing
  held units require an explicit new `--independent-language --paid-epoch 3` plan digest. Epoch 1 and any spent Modulate epoch 2 remain
  immutable evidence; an automatic Soniox claim forbids another operator Soniox call.
- **Key.** `config/prerecorded_stt.py` owns the Soniox model/key requirement for runtime and deployment validation. A missing
  `SONIOX_API_KEY` refuses before the independent claim and cannot consume that attempt; the GPU worker never receives it. Temporary vendor
  resources have best-effort cleanup and may persist to the documented 30-day expiry after a crash.

When strict CPU VAD finds no spans in a guarded window longer than the 60-second limit, recovery records an `independent_duration_limit`
refusal and enters `failed_held` before any paid start. Encrypted audio, worker VAD evidence and the maximum held speech census remain
intact; no words, silence or no-recoverable-speech result is invented. Successful upload siblings may complete as partial. The paid-redrive
tool requires a previously started intent and cannot adopt this no-spend refusal. The refusal rechecks the immutable audio URI and the
inspector's 0.1-second job-duration tolerance transactionally. A disabled setting, lower runtime cap or temporary allowance refusal for an
otherwise eligible window keeps retrying.

A retained-audio manifest that fails structural validation (not JSON, malformed shape, binding mismatch, no references, a reference without
its owner-scoped path or generation, an empty or overlapping slice, or a slice beyond its source or capture) records an
`invalid_retained_manifest` refusal and enters `failed_held` before any paid start; the delivery answers 2xx and nothing re-wakes the unit.
The manifest and its sources stay in place. A changed source digest, a reference outside the configured buckets, or any other download error
keeps its retry behavior.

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
names a parked owner. Exception (SCA-9622): a head refused only because a cloud-sync-on owner deleted its conversation
is retired as `privacy_blocked` after the pull commits (`omi_batch_pipeline_head_purged_total{reason="conversation_deleted"}`);
its unit still passes its own privacy and pool checks before any lease (PL-322). Unit ceilings compare at frame resolution: admitted record
durations are epoch-clock differences, and a frame-exact hour can read
3600.0000005 seconds.
Strict ordered merge remains authoritative; compute remains concurrent per owner.
`BATCH_PIPELINE_ASYNC_PROJECTION_ENABLED` (default `false`) restricts the batch
owner claim to ordered multipart assignment. Persisted receipts then drive
bounded tracked async bridge/playback/enrichment follow-ups, including a
post-playback redirect check for late bridge audio. Each coordinator has a
120-second deadline and at most two seconds for advisory-claim cleanup; timeout
frees the slot and retries the durable receipt on a later sweep. If the output conversation
was deleted, it settles through `settle_deleted_output`. All siblings still need
ready receipts before atomic usage/content/client completion. Both controls
are independent of new admission; rollback reuses the same queues and receipts.
See [projection tail controls](../batch-pipeline-serving.md#dark-projection-tail-controls)
for restart, privacy, ordering and p95 limits. Client fields and live STT ownership stay unchanged.

### Provider STT recovery wakes

Once the six-hour job sweep repairs a `provider_running` row, both sweeps retry with distinct task names and one token. Deferral or lease expiry rotates it. Set `BATCH_PROVIDER_RUNNING_STABLE_WAKE_ENABLED=false` to rotate on every repair.

### Paid quarantine recovery request lifetime

Each sweep attempts up to `BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE` candidates across cohorts
(1–64, default 16 even for malformed input). Held rows and dispatch errors count against the budget.
The global query cursor and rotating allowlisted cohorts keep later work discoverable.
`RecoveryStore.start` still fences paid intent
and ordered merge controls per-owner result order.

A quarantined unit with recovery state `held`, `prepared`, or `running` polls
as `processing` with `poll_after_ms: 3000`, including during admission rollback.
Terminal quarantine states such as `failed_held` report `failed`.
Privacy-blocked polls, uploads and re-uploads of purged units
(`erased_receipt.py`) get 409 `sync_batch_privacy_blocked`.

`BATCH_PIPELINE_RECOVERY_TASKS_ENABLED` defaults to `true`. The 20-second serving loop prepares the fenced recovery intent and queues a
named HTTP task on `BATCH_PIPELINE_RECOVERY_TASKS_QUEUE` (falling back to `SYNC_TASKS_QUEUE` when unset), using `SYNC_TASKS_INVOKER_SA`.
Production integration declares `batch-quarantine-recovery` (64 concurrent dispatches, eight/second, five attempts), so legacy sync
saturation cannot block recovery; dev uses its own queue. To roll back queue isolation, clear `BATCH_PIPELINE_RECOVERY_TASKS_QUEUE` on
integration.

The maintenance leader can also hand recently admitted, still-held units to the same path, oldest first:

- `BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS` (60 seconds to six hours) enables this
  pass. `BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS` must exceed the fresh window and may extend to the seven-day held expiry, draining
  older work in batches of one eighth the dispatch size. Both default to off; the ordinary sweep keeps serving other units.
- Past the catch-up window the sweep parks a dormant `held` unit (`quarantine_parked`), except a language-guarded unit with no recovery
  attempt, a recovery-enabled policy and staged input that still exists, which it dispatches.
- `BATCH_PIPELINE_PARKED_LANGUAGE_RECOVERY_ENABLED` (default off) with `_OWNERS` (uids or `*`) or `_UNITS` returns such parked units to
  `quarantined`/`held` with a fresh held deadline, one eighth of a dispatch pass at a time; see [language
  recovery](../runbooks/batch-language-recovery.md#parked-never-attempted-units).
- `BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_ENABLED` (default off) with `_OWNERS` (`sha256(uid)[:12]` tags or `*`) or `_UNITS` and
  `_MAX_PER_HOUR` (default 200) returns parked, never-attempted non-language `empty_asr` holds to `quarantined`/`held`; see [parked
  empty_asr recovery](../runbooks/batch-language-recovery.md#parked-non-language-empty_asr-units).

The target is `BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE` (integration's own HTTPS origin, separate from the worker audience) plus
`/v2/batch-pipeline/recover-quarantine`. The handler awaits the sole provider call and result persistence before replying. Any dispatch
failure falls back to inline recovery with the same token through the same transactional start fence, so at most one path can invoke paid
STT; the shared fallback metric records it. A disabled handler host or owner cohort returns retryable HTTP 503, never a successful ack.
Privacy, lease, content ownership and intent-token fences apply to every delivery.

Each prepared intent has at most one outstanding wake task. The sweep leases a wake on the job (`recovery_wake`, default 600 seconds,
`BATCH_PIPELINE_RECOVERY_WAKE_LEASE_SECONDS`) and names the task by intent token and wake sequence (`-w<seq>`); a live lease reports
`pending` and enqueues nothing. At expiry the sweep probes the previous task (`named_task_exists`, BASIC view): only an authoritative
NotFound, or three consecutive failed probes, mints the next sequence. A delivery of that same wake that leaves the intent prepared, or a
failed enqueue, re-arms a 120-second wake; a stale delivery never shortens a newer wake. `0` restores the legacy two-minute wake-name
generation on every sweep.

Integration declares a 3,600-second Cloud Run request timeout in both manifests, above the 1,500-second task dispatch deadline; Modulate has
a 300-second client budget. After an application 504 the executor thread may still persist the result; a retry adopts the same `running`
token and only reconciles artifacts, never a second paid call. Instance death can leave uncertain work held (including the 900-second
abandonment fence). That is not permission to reset the token: it requires provider result reconciliation or an explicit new epoch, never
blind retry.

Kill switch: `BATCH_PIPELINE_RECOVERY_TASKS_ENABLED=false` restores inline sweeping; enqueued tasks still use the same intent fence and no
historical `failed_held` intent is reset.

### Projection discovery progress

The [serving doc](../batch-pipeline-serving.md#projection-discovery-progress) owns the scan, page-sharing and hold-hint rules. Switches, all
default `true`:

- `BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED`: assignment (pending results) and async follow-ups (persisted/ready results) each advance a
  bounded 100-row keyset scan on `(committed_at, document ID)`, wrapping at the end. `false` restores oldest-100 discovery. Discovery order
  is only a hint: transactional predecessor, privacy, all-sibling readiness, receipt replay and paid-intent fences remain authoritative.
- `BATCH_PIPELINE_PROJECTION_FOLLOWUP_PAGE_ENABLED`: follow-ups use only the persisted/ready page plus one job read per receipt for its
  pinned policy; `false` restores the mixed page and per-candidate reads. Pending partial assignments and quarantine-held rows do not enter
  this page. Unchanged finishable receipts are retried each cycle.
- `BATCH_PIPELINE_FOLLOWUP_EARLY_COALESCE_ENABLED`: an already-ready sibling with the same immutable binding and pinned policy can skip the
  read-only session check after a successful same-process, same-page probe. The first live deletion and privacy walk must cover all of its
  inputs and outputs, and a fresh privacy token must match that walk's revision. The proof expires within 60 seconds. Any uncertainty runs
  the full check. Priority/owed work bypasses sharing.
- `BATCH_PIPELINE_PROJECTION_HOLD_UNCHANGED_SKIP_ENABLED`: the hold leaves an already-ready row with a finite follow-up due stamp unwritten
  unless its state, finish clock or backoff step would change, and a repair of those keeps the stamp (at or before now is due; later is a
  deferral). A sibling hint without a job bound to the upload makes the precheck take the full path. `false` restores the unconditional
  update.
- `BATCH_PIPELINE_FOLLOWUP_SIBLING_PRECHECK_ENABLED`: a periodically discovered attempt on a ready async row returns `incomplete` before its
  session check when sibling hints show that accounting would stop and the hold would write nothing. Same-page siblings share one verdict
  per binding, wakes and owed or outbox attempts never use it, and the exit seeds no durable due-clock preimage. While the durable follow-up
  due clock is active the precheck stands down. `false` restores the full attempt.

Read origin `task:batch_projection_followup` covers row fences and sibling completion scans; candidate discovery runs in its caller's
origin, so measure both. The query uses the composite index `projection_state ASC, committed_at ASC, __name__ ASC`
(`database/sync_pipeline_indexes.py`, generated `firestore.indexes.json`). `quarantine_held` obligations still require their ordinary fenced
recovery to succeed.

### Terminal batch assignment supersession

When sync assignment raises `SyncAssignmentSuperseded`, the batch projector persists a ready part receipt with `disposition=superseded` and
zero speech usage, with no conversation content, playback or enrichment for that part. Multipart and sibling completion still use the
ordered cursor and content ledger; successful parts retain their usage. Client results include `superseded_segments` with zero failures,
rather than reporting silence. A fresh transaction rechecks privacy/deletion fences, immutable binding and ledger ownership before
settlement; a concurrently committed assignment receipt wins. Account/protection revocation still follows the erasure path.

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

Batch projection also isolates recognized non-deletion privacy refusals in a versioned held ordering receipt, so they cannot strand
unrelated later captures. Settlement reproduces the refusal transactionally and keeps binding, ledger ownership and predecessor checks; it
writes batch control metadata only. Worker results, audio and part progress stay retained, follow-ups are fenced, and no user ledger, usage,
conversation or derived content is written through a refusal. Holds remain in the unfinished-obligation age metric. Repair uses the ordinary
fully fenced projector, retains once-only accounting, and never rewinds later ordering. See [serving](../batch-pipeline-serving.md) for the
protocol/repair rules.

`BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED` ships on (set `false` on the batch worker and CPU recovery roles to roll back). Parakeet
output with no words, or fewer than two alphanumeric characters for at least one second of measured VAD speech, gets one bounded retry. It
prepends the contiguous same owner/device/privacy-generation predecessor's onset-aware tail when available; otherwise it starts one second
before the first VAD onset. Prefix words never belong to the current unit. This replaces the padded retry rather than adding a second GPU
attempt; the 120-second quantum and dispatch-time funding checks still apply. Oversize retries go to fenced prerecorded recovery.

An empty result from the independent multilingual recovery cannot terminally dispose positive-VAD audio while the switch is on, including
sub-second speech. It stays `failed_held` with encrypted audio and the original paid intent intact; only strict-VAD silence may complete
without words. Operator redrive uses the same boundary. The switch does not bypass a recovery policy, allowance, consent or privacy fence.

Two independent switches (default off, read per call on the CPU recovery roles) narrow that boundary. Each settles a unit
`no_recoverable_speech` when Modulate and the second recovery provider both return a validated empty answer for it; neither opens the
other's case:

- `BATCH_PIPELINE_TWO_RECOGNIZER_EMPTY_CLOSE_ENABLED` covers unguarded units, with both `recognizer_receipts` and the two-provider or
  second-chance evidence. It adds no provider call and needs `BATCH_PIPELINE_TERMINAL_EMPTY_DISPOSITION_ENABLED`; the shadow lane reports
  the same outcome. Units already `failed_held` are not revisited, and the single-recognizer padded-empty path is unchanged.
- `BATCH_PIPELINE_LANGUAGE_GUARDED_EMPTY_CLOSE_ENABLED` covers language-guarded units (`unsupported_language`: Parakeet never ran) whose
  strict VAD found speech, with both receipts and the language-guard evidence. The settlement fence accepts a guarded
  `no_recoverable_speech` only while this switch is on and the job holds both empty receipts. A unit above the 60-second independent ceiling
  is never asked of Soniox, so it stays held. The settlement counter reports these closes as `language_guarded="true"`,
  `result="no_recoverable_speech"`.

Pieces parked before those switches keep their upload `partial`. An operator can finish such uploads by the same rule with
`scripts/batch_no_speech_close.py`; see [old uploads without words](../runbooks/batch-no-speech-close.md). Only the upload's record
moves to `completed`: its `no_speech_close` field names the pieces, which stay `quarantine_parked` and count as done for the phone.

A provider error, a refusal, a missing receipt or words from either recognizer keep a unit `failed_held` under both. The sub-threshold
silence rule is unchanged.

Recovery exception boundaries, including the async independent Soniox call, emit `event=batch_recovery_stage_failure` with bounded
stage/reason and the exception type name only. They do not imply terminal failure (`event=batch_recovery_failure`).

Worker recovery/validation handoffs and CPU recovery failure settlements carry `measured_held_vad_speech_seconds` on the job: the validated,
unpadded VAD union, never captured duration or transcript length. A pre-VAD failure records `null` (unavailable); observers must hold the
ramp on unknown evidence and never interpret it as measured zero. Worker handoffs also carry a separate `worker_vad_receipt` with
`version: 1`, `state: measured`, integer `speech_samples`/`captured_samples`, `sample_rate_hz: 16000` and `input_uri_sha256` binding the
staged input URI. The lease CAS validates its input, duration and agreement with measured seconds before storing it; `worker_empty_evidence`
is unchanged.

`tests/integration/test_recovery_custody_conformance.py` (PL-049/050) qualifies these custody/evidence rules across the Firestore emulator,
Postgres and simulator. Run with `OMI_REQUIRE_STORE_BACKENDS=all`; a skipped store does not establish parity.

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

### Head wait: retry timer and gone-head skip

Both apply to every account on every ordered-merge commit; the head wait itself
is unchanged. The serving scans read old stock at most once per 900 s per process, and so the follow-up
discovery page unless `BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS` is set (`0` reads every
pass). The newest-commits read runs on every pass.

Retry timer: a commit refused only because a ready row is still inside the head wait leaves the instant that wait ends
(`OrderedMerge.wait_due`). The GPU pump sets one in-memory timer per owner (at most 4,096) and drains the owner again one to three seconds
later, with at most two timer drains at once per process. A failed timer drain is tried again after 2 s and 5 s; a drain that failed after
publication gets one such timer. An owner held at the projection depth gets none. The commit rule is the same; a lost timer leaves the owner
to ready discovery.

Gone-head skip: a ready row commits without the head wait when every pending row captured before it is gone. Gone means:

- `dead`; or `ready` / `retry` with `available_at` later than now plus the head wait (`not_due`); or
- `aged`: admitted at least 86,400 s ago (`MERGE_GONE_HEAD_SECONDS`), still without a result, and also that long on its own clock
  (`available_at` for a `ready` or `retry` row, lease expiry for a `leased` row).

Never gone: a live lease, `provider_running`, `privacy_blocked`, a `vendor_held` row whose `vendor_hold.redrive_at` falls within the wait or
is missing, or a `provider_pending` row made eligible within the last day. The stale-head canary
(`BATCH_PIPELINE_MERGE_STALE_HEAD_UID_ALLOWLIST`) takes precedence for its listed owners. The rows ahead are read once outside the commit
transaction (33 earliest pending rows on the strict path, the 32-row probe page on the fresh-first path; a longer backlog keeps the wait)
and each passed row is read again inside it, so the commit locks only those rows. The committed row carries `gone_head_skip: true` and never
`head_wait_bypass`; the passed rows append later as `late_capture`. Units of one sealed native recording still commit in order, and head
wait off keeps strict order. Skips log `event=batch_merge outcome=gone_head_skip` with `head_state` and `reason` (`dead`, `not_due`,
`aged`).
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

The [protected-share change note](changes/2026-11-16-protected-share.md) records query/claim budgets, metrics, mixed-version behavior,
activation prerequisites, ramp and rollback. Every composite must be READY before enabling on any role. Activation needs a separate lead
ruling with synthetic-load evidence. Lease urgency alone does not establish a two-hour
transcript/projection/composition outcome.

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

Production values on backend-sync, backend-sync-backfill and backend-integration are pinned by `tests/unit/test_batch_vendor_route_table_prod.py`.
Existing units keep the due time calculated at admission from the enter seconds. See the [change note](changes/2026-12-01-batch-vendor-overflow-ten-minutes.md).
The [capacity runbook](../runbooks/batch-vendor-routing-capacity.md#overflow-when-the-gpu-floor-is-full) covers saturation.
