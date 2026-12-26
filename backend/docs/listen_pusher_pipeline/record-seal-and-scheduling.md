# Record seal and scheduling

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

## Tiered batch upload coalescing contract

`BATCH_PIPELINE_COALESCING_FREE_WINDOW_SECONDS` (free fresh) and
`BATCH_PIPELINE_COALESCING_BACKLOG_WINDOW_SECONDS` (free non-fresh) each default
to **60**; valid extended values are bounded at **900** seconds. Paid, trial and
unknown entitlement retain 60 seconds and legacy packing. R7-parked backlog
stays parked. Setting both windows to 60 rolls back new extended holds.

Accepted hold rows freeze `profile`, `window_seconds` and the first-member
`release_by`; joining never slides the deadline. `extended_v2` bounds membership
at 16, source audio at 600 seconds and capture span at 600 seconds, with existing
byte/file/owner/global quotas unchanged. Missing, expired or incomplete fleet
capability evidence uses legacy packing; the rollout owner must attest every
reader/completion release before enabling extended creation. Keep compatible readers until accepted groups finish. Quota saturation keeps
ordinary admission.

Server-authored `upload_arrived_at` and `upload_entitlement` survive original intakes and merged completion. Entitlement labels are only
paid/trial/free/unknown.

- `omi_batch_pipeline_created_units_total` counts first non-shadow unit admission.
- `omi_batch_pipeline_upload_to_transcript_seconds` measures each accepted original through first durable transcript publication.
  `timing_origin=""` is request arrival. `timing_origin="wal_seal"` covers iOS uploads with a valid `X-Omi-Upload-Wal-Seal-Age-Ms` and
  explicit hold state, and adds device time from the oldest WAL's seal to send. `app_platform` is `ios` or `unknown`; `hold_state` is
  `none|bg300|fg_preview300|fg60|unknown`.
- `omi_batch_pipeline_inter_upload_gap_seconds` records request-arrival gaps between accepted originals sharing the exact
  owner/session/coalescing key, only after commit. Labels are `entitlement=paid|trial|free|unknown`, `freshness=fresh|backlog` and
  `boundary=within_group|between_groups`. Replays, bypasses, missing/reordered clocks, retired/missing heads and final pauses without a next
  upload are unmeasured.

See the [change note](changes/2026-11-17-tiered-upload-coalescing.md) and [rollout/capability
schema](../runbooks/batch-upload-coalescing.md).

## Partial finishes for retained recordings

Batch GPU compute admission returns partial receipts within a four-second server budget, below the worker client's five-second timeout.
Completed decisions survive a slow dependency; unfinished and unreached leases receive `retry_after: 30` without an allow or a policy hold.
Evaluation remains serial. Each blocking substage uses the DB executor and exports identifier-free stage timing; per-lease errors log only a
bounded exception class. Cancellation cannot stop an already running database RPC or commit: it may finish a conservative backfill
reservation or lease-fenced seal, but cannot grant unfinished work or schedule another substage.

Recording admission runs on its own serving loop, with a stop-aware 20-second wait after each pass, independently of reconciliation and
recovery dispatch. Each pass selects ten due `record_pending` rows and runs at most four admissions concurrently; all finish before the next
pass starts, and the intake transactions and partial-generation CAS remain authoritative. `event=batch_drain_pass` reports selected
`row_count`, observed `partial_count` and elapsed `seconds`, without recording identifiers.

[ADR 0007](../adr/0007-partial-retained-recordings.md) separates availability from complete-tail proof. Repair may mark a completed,
batch-owned recording partial after 1,800 seconds when complete proof refuses its tail or size budget. Fresh producer inventory is still
required; a live or unidentified producer waits for its own drain or death proof, without an age expiry. The transaction rechecks the
current row, pending job, deletion/tombstone/PCS and privacy generation. Custom-STT/BYOK rows remain excluded. No audio is deleted.

`record_audio_partial` carries a closed reason, upload revision, finish time, generation and applied generation. `record_audio_closed` stays
false. The separate partial barrier must match the upload revision and have no pending producer tokens. A late producer's clean close cannot
upgrade this receipt to complete. `RECORD_AUDIO_PARTIAL_ENABLED` is on unless explicitly `false`; off stops new partial finishes and
continuation admission, preserving accepted jobs.

The record-pending drainer owns an encrypted, generation-pinned plan. Partial units are at most 300 seconds and 256 references; bindings
stay at most 128 siblings. Pages advance only after their content ledger is durably complete, under the same transactional privacy fence and
recorded payer policy as ordinary batch work. The source snapshot and coverage are bounded at 8,192 entries, and the encrypted plan at 8
MiB. Exceeding a bound retries with audio retained; it never truncates a listing or manifest.

An active page uses the one-minute reconciliation cadence. After a generation completes, inventory is listed at most hourly (including retry
after a listing failure).

- **Retirement.** After 24 hours without a changed inventory, the coordinator enters `partial_retired` and increments the closed
  `outcome=retired` rerun counter once. No audio or plan is deleted, no completion/TTL receipt is created, and the conversation remains
  partial with `record_audio_closed=false`.
- **Rearm.** A later producer upload that increments `record_upload_revision` lets the repair pass refresh the partial barrier, after fresh
  producer inventory, and reopen the coordinator with its prior coverage. A storage-only late arrival without that revision signal is **not
  automatically picked up after retirement**; operator recovery must rearm it under a separately authorized repair. A matching partial
  barrier skips producer inventory entirely, including for retired rows.
- **New generation.** A changed storage inventory creates one only after the prior generation settles. It subtracts actual recognized
  source-frame coverage, including gaps inside earlier padded units, and sends only newly stored audio to the normal worker. Previous frames
  are never charged twice. Replayed pages share immutable content identities and projection receipts.
- **Projection.** Every partial pass, including the first, preserves existing text, IDs, translations and user edits. Incoming sentences are
  added only in empty spans: any overlap or ambiguous stored alignment keeps the original text and omits that new sentence. Incoming
  alignment must be valid both before and after shifting to the conversation clock, even for an empty initial transcript; negative offsets
  are omitted.
- **Refusals.** Recorded BYOK policies are refused before plan/audio reads and again at atomic intake, including late generations; discard
  is rechecked at the same points. Initial refusals and continuation outcomes have closed counters.

An applied-generation receipt replaces the prior partial result while remaining explicitly partial.

The conversation API exposes optional reason/generation metadata; clients render the available transcript. The paired seal census selects
only the partial receipt's version, reason and generation fields, counts partial/applied/pending and unprovable separately, and excludes
explicit partial finishes from unfinished.

Closed metrics: `omi_record_audio_partial_reruns_total{phase,outcome}` on the CPU serving process; the repair log metric
`omi_record_audio_partial_finishes` by reason. Repair row/pass logs count partial separately from complete seals. The durable marker is the
census.

### Exact-membership repair hold

The guard is disabled when both the expected revision and manifest are absent.
When enabled, repair writers
require an exact path list from the dedicated Secret named by
`recordRepairHold.secretName`; `recordRepairHold.revision` must match the
manifest's revision. Missing, malformed or mismatched input refuses the
affected write. The hold checks exact `users/{uid}/conversations/{cid}` paths
at the seal, no-job backfill, partial-finish, partial continuation and atomic
continuation-admission boundaries. It adds no recording marker and emits no
membership paths. Deleted and privacy-blocked rows retain their existing
handling. Phone late-upload acceptance remains on its separate path.

There is no time-based expiry. Release only individually cleared recordings
with a new reviewed revision. For the Dec 23 incident, first fix the refusal
and verify decoding and interior coverage, including raw-live files and
confirmed pauses. Keep unexplained gaps pending and gaps of at least 30 seconds
open for phone uploads. Release five clean recordings first. Check for one
transcript per recording, no additional conversation or notification, and
the remaining budget before expanding. The guard also covers producer seals, lease recovery, WAL wakes,
orphan registration and native admission. Session custody, upload revisions
and receipts continue. Recheck newly arrived bytes before each release.

Only after independent approval, use a private Secret Manager version N of
`record-repair-hold` with manifest revision string N. Mirror identical bytes
to immutable Kubernetes Secret `record-repair-hold-N` under key
`RECORD_REPAIR_HOLD_MANIFEST_JSON`. Set all four production Cloud Run
`RECORD_REPAIR_HOLD_REVISION` values to N in the overlay. Compose binds
the pinned secret, including on backend-integration. Set
`recordRepairHold` enabled with revision N and that Kubernetes secret name
in production values for batch-pipeline-worker, backend-listen, pusher
and pushd serve. Run `python3 backend/deploy/compose_runtime_env.py` and
repeat with `--check`. Overrides outside versioned values evade this check.
Verify actual rendered bindings for the repair CronJob, sweeper, seal
worker and all producers. Supply the same pair to any manual apply process.
Never mount the manifest on the general batch worker.

Validate the manifest privately before rollout. A broken pin can block
unrelated transitions or prevent pushd startup. Verify matching revisions
and no old replicas, in-flight jobs or unguarded manual writers before
relying on any change. A matching stale pair passes local validation.
Restore prior membership and repeat these checks to undo a release.

Release order: keep `recordSealRules.partialEnabled=false` until every old pusher has drained. Roll pusher first; require rollout completion
**and** an authoritative PodList with zero old-image pusher instances, including terminating ones. Roll all CPU admission/projection hosts
and API, then the batch worker and repair image. Existing Jobs retain startup env, so wait for or stop every old/previously enabled repair
Job, then enable the partial switch for new repair Jobs. Held pages use the operator redrive path.

## Retained seal proof rules

`RECORD_SEAL_REPAIR_FRESH_ENABLED` defaults true (`false`, `off`, or `0` disables it). The repair coordinator borrows up to half of its
slots for newest-first `record_pending` jobs enqueued 60 seconds to two hours ago, polling the live head every 15 seconds independently of
the saved sweep frontier. Fresh attempts and ordinary backlog loans have a 90-second limit; fresh retry spacing is 120 seconds. Pending-job
discovery retains half the original worker budget, its urgent deadline ordering and its ordinary-job reserve; conversation discovery retains
the other half plus unused job capacity. Idle fresh capacity returns to backlog work, and with one worker the existing sweep runs alone.
Successful fresh seals atomically set `available_at=0` so intake sees them before ordinary retry wakes. Admission still checks the sealed
barrier, retained audio, privacy generation, and provider policy, and the seal transaction preserves live intake claims. The CronJob uses
minute ticks with `Forbid`. Rollback: disable the switch and restore `recordSealRepair.schedule="*/5 * * * *"`.

Retained admission and seal repair keep the earlier retained object's bytes on divergent overlaps and reference only the later object's
uncovered tail. The manifest reader verifies each complete decoded source digest and reads those same frame slices; it never reorders or
re-resolves overlaps. An overlap larger than the previous object's full PCM span still refuses. Decode, checksum, size, reference, unit,
finish and tail checks remain required; tail tolerance stays 0.1 seconds. `RECORD_SEAL_OVERLAP_TRIM_ENABLED=false` restores byte-equality
refusal. A short singleton last-object precheck defers to the full walk for multi-object rows. [Fixed
slices](changes/2026-12-18-record-read-cost.md) can prove a short tail before download. Possible successes still require [verified
reads](changes/2026-12-15-listed-gcs-reads.md). Chunk starts are quantized once to the first capture's 16 kHz sample grid; overlap trimming
and manifest placement use that same boundary. After a partial trim, the next overlap is checked against the full previous object span.

`RECORD_TOKEN_LEASE_MODE=off|shadow|serve` defaults off; shadow records leases without changing seal decisions. Serve honors
`RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT` (default 0) with salt `record-token-lease`. Only observed custody appends and frame batches renew
`last_signal_at` / `lease_expires_at` / `signal_source` inside the token map. `RECORD_TOKEN_LEASE_SECONDS` defaults 3600 (1800–7200).
Registration also persists `append_late`, so a committed registration whose reply is lost returns the same late observation. Manifest
admission renews custody-source tokens only in the serve cohort; it cannot extend frame-producer leases or fail shadow requests. A failed
pusher registration remains an abandonment candidate. Metadata renewal failures do not interrupt frame storage or close the live socket.

Exact custody tokens additionally cover the backend-sync request timeout from `config/cloud_run_request_timeouts.json` plus
`CUSTODY_REQUEST_MARGIN_SECONDS` (300s), giving a 3900s minimum. The production sync overlay pins `--timeout=3600s`, which must match that
config. Stock tokens use a fixed `RECORD_TOKEN_LEASE_DEPLOYED_AT` serve-enable epoch and lapse by enable + lease; retry wakes and refusal
stamps cannot extend them. Lease lapse never substitutes for retained-tail proof. Custody uploads first acquire an exact fence and bump
revision only after durable acceptance; failed/refused uploads clear only that fence. Intentionally disabled archives do not advance the
revision or schedule recovery, and clear any fence already acquired. A serve-created podless custody fence retains its own lease exit in
off/shadow; accepted bytes still schedule recovery after a mode rollback.

- **Receipts.** An accepted durable append whose exact fence was lost records a revision bump and partial continuation transactionally, with
  an idempotent per-request receipt under the conversation's `record_custody_recoveries` subcollection. Normal finish writes the same
  terminal per-upload receipt inside the revision transaction, so an ambiguous committed finish retries without a second bump or
  continuation. The receipt retains the late decision and winning completion attempt: a lost commit reply still counts once, and a separate
  finish replay stays read-only. Before creating any new receipt, finish and committed-fence recovery enroll the account/privacy authority
  in the same transaction, including refused uploads and paths that need no continuation. Receipts expire after 24h through the active
  repair CronJob, using their server `recorded_at`; only receipt metadata is deleted.
- **Acceptance.** A nonempty deliberately selected archive subset is durable acceptance, while an archive exception is a refusal.
  Closed/partial WAL retention validates both datetime bounds before IO; an unfinished row preserves the upload route's ordinary response.
  Before staging, an upload with only `recording_session_id` resolves its user-scoped conversation through the same resolver as record
  admission and fences that target. If the session does not resolve, the original response is unchanged and there is no custody append for
  an unknown target.
- **Continuation.** Captured native input pins `record_input_upload_revision` on its jobs while lease observation is enabled. A newer append
  schedules partial continuation regardless of conversation status; uncaptured admission reads the current revision and CAS-validates it
  after staging. Separate continuation jobs enter `record_recovery_waiting` until the original ledger/publication is complete; old worker
  images cannot schedule that state. The active repair CronJob and current workers CAS-promote it to `record_pending` independent of lease
  mode, checking privacy again. Original work and projection bindings are not rewritten.
- **Rollout.** Producer Helm env bindings use the shared runtime ConfigMap; Cloud Run and that ConfigMap render the same
  protected-environment `RECORD_TOKEN_LEASE_*` input vector with off defaults. Roll every producer before setting the separately typed
  repair vector to serve; the first serve-enable epoch stays pinned.
- **Late-append count.** Frame counting follows successful durable window/object commit. Custody accounting observes the post-storage
  renewal/finish transaction in shadow, non-cohort and serve requests, including throttled renewals, and counts each request once only after
  accepted storage. This includes a new pusher session's first durable frame when an older token on the still-open row has lapsed;
  registration alone never increments the counter.

The active repair CronJob exports the sampled oldest-unsealed age and child probe counters on `/metrics`, scraped every 15s, without
enabling the idle worker. Memoized waits do no token IO; observed append heartbeats coalesce to lease/2. Serve-only frames after complete
seal re-open the row and use the partial continuation for interior gaps. Late WAL holes are retained create-only for that same worker; raw
audio stays retained. See the [review fixes](changes/2026-11-09-token-lease-review-fixes.md).
See [rollout and rollback](changes/2026-11-09-record-token-lease.md).

Only the independent repair job opts into retrying `record_upload_failed` rows. `RECORD_SEAL_UPLOAD_FAILED_REPAIR_ENABLED=false` disables
that rule. After full proof of retained audio and dead producers, repair clears the failure flag and seals in the same transaction, fenced
by the unchanged row, job and upload revision. Every failure mark increments `record_upload_revision`, including a repeated mark while the
flag is true; inline finish and the sweeper still refuse the flag. Repair emits the closed `upload_failed_cleared` disposition and the
numeric `trimmed_divergent_overlaps` row field, with no source identifiers.

Worker chart `recordSealRules.overlapTrimEnabled` and `recordSealRules.uploadFailedRepairEnabled` are independent default-on rollback
controls. Roll all pusher failure-marker writers before allowing failed-row repair: old writers make a repeated mark a no-op, which cannot
fence a repair. New Jobs take the chart env; stop active repair Jobs for immediate rollback.

Overlap rollback must set `RECORD_SEAL_OVERLAP_TRIM_ENABLED=false` on every CPU admission role as well as worker
`recordSealRules.overlapTrimEnabled`; a worker-only override does not roll back CPU admission. In prod the listen value is a literal in
`prod_omi_backend_listen_values.yaml`: change it by a reviewed PR and listen deploy, because the chart refuses any `privateEnv` overlay once
`privateSecretEnv` is set (#25660). In dev the `privateEnv.RECORD_SEAL_OVERLAP_TRIM_ENABLED=false` override still emits exactly one env
entry.

## Record drain pacing

`RECORD_DRAIN_IDLE_WITHOUT_PROGRESS` defaults to `on`. Only `off` after
trimming whitespace and lowercasing disables it; unset and other values keep
it enabled. The capacity control lives in `config/record_drain.py`.

A full page continues immediately only if a row left `record_pending` for
a non-dead state and privacy blocked no rows. Otherwise wait 20 seconds,
as for partial pages. Admitting a child while its parent stays pending
does not count as progress. `RECORD_DRAIN_IDLE_WITHOUT_PROGRESS=off` restores
the old full-page behavior. Privacy blocking, partial-page waits and
`RECORD_DRAIN_PRIVACY_DEFER_SECONDS` (default 900) remain independent.
See [drain pacing](changes/2026-11-14-record-drain-pacing.md).

Within a pass, rows a seal woke (`available_at` 0) are claimed before the
backlog, for at most half the page. `RECORD_DRAIN_WOKEN_FIRST=off` restores one
shuffled page. See [woken first](changes/2026-12-24-record-drain-woken-first.md).

[Inventory overflow](changes/2026-12-18-inventory-overflow.md) retries after
60s, 5m at 10m, daily past 1h. `RECORD_DRAIN_INVENTORY_BACKOFF=off` restores
60s; rows already deferred stay 24h unless `available_at` resets. Compare [admission retries](changes/2026-12-11-audio-discovery-admission.md)
with [retained reads](changes/2026-12-16-retained-gcs-fragments.md).

### Held staging input expiry

`BATCH_INPUT_EXPIRING_ENABLED` defaults on via `config/refactor_modes.py`; `false` is the kill for new day-59 transitions in the held sweep.
The transition applies only to inputs under `session-staging/`, the one prefix the bucket still deletes by age. Every other held or parked
input is kept and stays releasable at any age (#27930, `input_retention.age_deleted`). Eligible GPU-quarantined and assignment-held staging
inputs use `audio_staged_at` for replacement objects with a finite positive numeric clock, else `enqueued_at`. Two unusable clocks never
authorize `input_expiring`. Exact-bundle repair stamps the new object time without changing original enqueue. At 59 days the job retains its
audio, results and paid history as `state=dead`, `dead_letter_reason=input_expiring`, with `input_expiring_at` and `input_expiring_leg`
(`gpu`, `assignment` or `allowance`). Two indexed urgency streams (legacy enqueue and current restage clocks, limit 128 each) run before the
ordinary held name page; index readiness precedes rollout. The `BATCH_HELD_DEAD_LETTER_ENABLED` sweep kill also remains effective.

The `failed/batch_artifact_missing` upload wire shape and exact-bundle custody-repair protocol carry needs-attention and GPU re-upload.
Checked operator GPU requeue or target-restorable assignment release is the manual exit, even with the new kill off; polling and nightly
held-expired redrive never reopen it. `omi_batch_held_oldest_age_seconds{leg="staged_input"}` warns above 51 days with fresh sample evidence
only for `age_deleted` held inputs (indexed via `input_age_deleted == True` at job write time), excluding kept `owners/` audio; both
thresholds derive from the 60-day staging lifecycle ([runbook](../runbooks/held-staging-inputs.md)).
`omi_batch_staged_input_clock_invalid_total` counts malformed clocks in bounded samples (not a distinct-row census), and an unusable clock
on an `age_deleted` input sets `omi_batch_timeliness_scan_truncated{leg="staged_input"}` to 1.

## Recent record post-seal scheduling

`RECORD_SEAL_WAKE_PRESERVED_ENABLED` and `RECORD_FOLLOWUP_WAKE_ENABLED` default on (cuts 1 and 3); explicit false/off/0/no disables either
independently. A concurrent seal wake survives an intake refusal, and eligible recent single-unit native records wake the bounded follow-up
slots.

`RECORD_NOTES_EAGER_ENABLED` (cut 2) and `RECORD_FRESH_MERGE_ENABLED` (cut 4) default off in code and are explicitly false on dev/prod CPU
runtime bindings.

- **Notes off:** admission writes no completion owner and projection uses the per-unit settle path, even for an earlier completion marker.
  Both delivery adapters apply the producer fence only to obligations carrying cut-2 producer metadata, and ignore pre-existing producer
  maps.
- **Fresh merge off:** the sibling guard returns before reading predecessors, and the sibling bypass query is never used. Enabling cut 4
  activates the sibling guard and its bounded independent-record bypass together.

The recording end is retained in `record_finished_at` independently of both staged flags. No privacy, custody or provider backlog gate
changes.

Ramp cut 2 only after the lead has end-to-end evidence for lease-mode-off revision snapshots, reopen/reseal/projection delivery, canonical
processing holds and the paid-run bound; the opt-in lease-off path is a known blocker because its producer revision is missing. Ramp cut 4
only when every CPU and GPU merge writer is at a verified sibling-guard image. Each is then set true explicitly on its readers. GKE
image-only rolls with absent env keep both cuts off; read back any explicit true live value and clear it before that staged rollout.

[Measurement, costs and verification](changes/2026-11-14-record-post-seal-latency.md).

Stage timestamps reuse existing writes: `record_sealed_at` on the conversation at actual barrier closure (pusher/repair/orphan);
`record_intake_claimed_at` on the pending claim and every admitted sibling; `record_ready_at` at admission after staging;
`record_first_leased_at` at the first GPU lease, using wall time inside the committing lease transaction. Retry leases preserve the first
lease timestamp, and historical rows lacking a clock stay unknown. Instrumentation adds zero Firestore reads and zero document writes. The
Home list field projection includes `notes_written_at`.

`omi_record_notes_to_home_read_seconds` records a Home-ready row's first observation per process/notes revision (bounded local dedupe, 8,192
entries), only for recordings ended within 30 minutes and notes written at or after that end. It measures backend row observation, not phone
rendering.

Size-rollover output sets prepare at most 128 notes outbox rows per completion pass. A non-final pass checkpoints prepared canonical IDs on
the content ledger and leaves ready receipts discoverable; completion replay skips those IDs, so a restart cannot multiply notes revisions.

Notes hold checks reuse the canonical conversation rows already read by content completion's visibility/redirect walk and do not request
full-row exports from the privacy guard. A known input-upload revision that differs from the current sealed revision retains the ordinary
settle policy. Privacy, generation and account fences still run in the completion transaction before any notes writes.

### Staged source-frame close protocol

`PUSHER_RECORD_CLOSE_NOTIFY_ENABLED` remains default off. The experimental wire
now requires `record_close_protocol=3` and an exact version-3 capability; v2
peers keep the existing closure path. With both sides opted in, a source-frame
reservation pins archive and relay ownership and commit joins the retired
binding's original archive before its ordered audio watermark. Successor
creation is not a close prerequisite. Each attempt has a five-second bound and
the pending handshake a thirty-second deadline; expiry preserves custody fences.
Prepared EOF/deadline recovery still blocks default-on admission. See the
[Q12-S boundary note](./changes/2026-11-15-q12-s-source-close-boundary.md).

### Native record WAL custody handoff (phase 1)

`RECORD_WAL_HANDOFF_ENABLED` defaults **on** (`ops_kill`, SCA-5807); false/0/off/no refuses new handoffs through the strict coverage path.
Admission is limited to consented `batch_live_v1` owners with matching source/device and a fresh privacy/deletion fence. It does not enable
token leases or provider work.

Before negative coverage memos or decoding can discard upload paths, every original file is validated and retained create-only under
`record-wal/{uid}/{conversation_id}/`. A versioned, all-file receipt pins its plaintext digest/size/name, codec/time, object generation and
stored checksum. The same transaction advances the record upload revision and creates stable per-file obligations and outbox wakes. A
rebundled file reuses its obligation. Outstanding receipts, work and originals have **no routine TTL**; explicit privacy erasure overrides
retention, including pre-receipt object orphans.

Acceptance uses the **202** contract with a stable `bp_wh_` polling handle. Status stays `processing`, reason `source_alignment_pending`,
with a five-minute polling hint. Phase 1 never returns completed or the empty covered 200 for these originals, never creates an STT
reservation, and never treats an old native job's completion as this upload's disposition. Shipped clients retain their local files at 202.
Admission rollback preserves accepted receipt readers, status, erasure and outstanding work. Keep a receipt-capable artifact serving until
all obligations have settled; an older artifact cannot interpret them.

The fleet timeliness sampler exports `omi_record_wal_handoff_pending_files` (exact indexed count),
`omi_record_wal_handoff_oldest_age_seconds`, the last successful sample timestamp and the exact `omi_record_wal_handoff_pending_bytes`
gauge, which includes conservative storage reservations and crash-orphan attempts across both stage namespaces. An unavailable sample
exports unknown values, never a healthy zero. Answer counters have only `accepted`, `replayed`, and `refused` outcomes;
`omi_record_wal_handoff_capacity_refusals_total` has only `owner`/`global` scope labels. No metric label contains an identity.

New files reserve capacity before object writes: defaults 256 MiB/200 files per owner and 4 GiB/10,000 files globally, configurable via
`RECORD_WAL_PENDING_OWNER_BYTES`, `RECORD_WAL_PENDING_OWNER_FILES`, `RECORD_WAL_PENDING_GLOBAL_BYTES`, `RECORD_WAL_PENDING_GLOBAL_FILES`.
Quota exhaustion returns the original strict 503; retries reuse reservations, and only completed privacy erasure releases phase-1 capacity.
Both purge flows sweep all conversation-prefix generations and crash orphans in the private archive bucket before releasing metadata/quota.
Custody acceptance alone proves no recovered speech. See the [dated rollout and capacity
contract](changes/2026-11-15-record-wal-handoff.md).

### Native record WAL custody handoff (phase 2: settlement)

`RECORD_WAL_HANDOFF_SETTLE_ENABLED` defaults **on** in code (`ops_kill`); false/0/off/no
holds every admitted original exactly as phase 1. Production pins both
`RECORD_WAL_HANDOFF_ENABLED` and this switch to `false` until Release approves
activation; activation also waits on phase 2b (durable recovery of uncovered
audio). On a closed record whose units have all committed, phase 1 first
commits the exact originals (contract B29), then the route decodes the upload
and runs the `record_envelope_v2` proof against the record's units
(`utils/batch_pipeline/record_wal_settle.py`). Each decoded unit gets one clock
offset within 0.3 s; at that offset:

- **Level:** in every 100 ms upload window above -45 dBFS (the final partial
  window included), at least 80% of the upload's loud 10 ms hops need record
  sound at the same hop, above -45 dBFS or within 15 dB of the upload.
- **Shape:** every 500 ms sliding block (every 100 ms) with speech needs the
  record's 10-band log-mel pattern, each band's block mean removed, to
  correlate at 0.5 or more. Unrelated audio, another voice, babble or steady
  noise does not.
- A unit under 250 ms with speech, or whose speech is too sparse for any shape
  block, holds (`speech_too_short_to_prove`).

Decode, features and record reads share one budget per upload (256 MiB, 8 objects, 30 s of wall clock); running out is `check_failed`.
Calibration on public LibriSpeech pairs through real Opus (`backend/testing/record_wal_settle_calibration.py`): no false rejects on 176 true
pairs, no false accepts on 279 unrelated pairs, 1 of 44 replaced one-second stretches accepted; a 60-150 ms tail replaced at the very end of
an otherwise matching unit passes (known limit). Quiet windows need no record audio. Outcomes: `covered`, `speech_outside_record`,
`record_quiet_where_wal_speech`, `record_audio_differs`, `speech_too_short_to_prove`, `no_record_units`, `check_failed` (never memoized;
uncovered outcomes are memoized under the coverage-wait key with an `envelope_v2:` prefix).

- **Covered:** with every exact original already committed, one transaction
  re-checks owner authority, the privacy generation and data protection level,
  marks each pending obligation `settled`, drops its outbox and pending-since
  fields, releases its capacity reservation and stamps the bundle `settled_at`.
  The route answers the empty covered **200**, and status for the `bp_wh_` handle
  answers `completed`, reason `source_alignment_settled`. Originals stay
  retained (no routine TTL; privacy erasure still deletes them and releases
  nothing twice). A wrong covered answer can cost transcript, never audio.
- **Uncovered, record closed:** the route returns the retryable coverage **503**, including on a memo hit. The server originals, pending
  obligations and capacity reservations remain held. A retry reuses them and rechecks coverage once the memo expires or the record units
  change. `bp_wh_` status readers continue to serve persisted receipts.
- **Record open, or closed with a unit not yet committed:** never settled (`deferred_open_record`, `record_jobs_pending`). Without a prior
  handoff the upload takes the existing strict path: an exact byte match still aliases, anything else gets the 503 that keeps phone custody.
  With one, the route answers that 503 directly.
- **Source positions present:** the route runs position proof reads only for uploads in the active position settlement cohort. A proof that
  settles answers the upload before this check. A proof in settle mode that did not settle, or found a conflicting span, means the envelope
  check never runs and never settles (`position_proof_required`); the upload then gets the pending 503 (prior handoff) or the strict path.
- **Other filename layouts:** uploads whose names lack the structured handoff header take the strict coverage path. Structured headers still
  require valid frames before the handoff can commit.
- **Partially covered bundle:** every file of the bundle must be covered; one uncovered file keeps the whole bundle held and the phone copy
  unreleased.
- A privacy or authority change between handoff and settlement leaves the files held.

The phone retains and retries uncovered WALs. Server-side transcription of uncovered spans (phase 2b) is not built; until it is, held
originals occupy capacity until erased and the switches stay off in
production.

**Shadow.** `RECORD_WAL_SETTLE_SHADOW_PERCENT` (default 0; 1/10/50/100 on
backend-sync only, anything else 0) runs the v2 proof read-only on uploads the
strict path refused for a closed, committed record, and counts
`omi_record_wal_settle_shadow_total{v1,v2}` (v1 is the level rule alone) with
fetch bytes and seconds. It writes nothing and changes no answer; percent 0
performs no fetch or decode; one shadow runs per process at a time (others
count `omi_record_wal_settle_shadow_skipped_total`) with a 10 s wall clock.

`omi_record_wal_handoff_settlements_total{outcome}` counts settlement outcomes (plus `memo_uncovered`, `deferred_open_record`,
`record_jobs_pending`, `position_proof_required` and `write_failed`), and `omi_record_wal_handoff_settled_speech_seconds_total` the speech
the record already heard. See the [settlement change note](changes/2026-11-30-record-wal-handoff-settlement.md) and the [retry and proof
gating follow-up](changes/2026-12-08-record-wal-settlement-retry.md).

### Native record WAL packet-hash diff

On a fresh check of a first copy from a known device, `utils/batch_pipeline/record_wal_packet_diff.py` hashes every Opus packet of every
uploaded file (no decode) and diffs it against the conversation's Opus `raw-live/` packs through their `audio-custody-manifest-v1`
per-packet SHA-256. It writes nothing and never raises. It runs before the strict path's decoded-PCM comparison (`_covered`), whose decode
removes the staged upload files.

- **Match rule.** A packet matches only by identity: equal (SHA-256, duration, size) to the live packet at a unique position placed by an
  anchor of four distinct consecutive digests or by one diagonal step from a placed neighbour, with placements strictly increasing and
  time-contiguous, and no live packet claimed twice.
- **Near packs first.** The manifests of packs captured within 10 s of the uploaded files are read first. If every packet of every file is
  there, no more than 10 s from its own time, the answer is `matched` (`near=True` in the log) and the rest of the record is not read. A gap,
  a phone clock further off, the same bytes twice in the packs read, or a pack without capture times leads to the full read below, with the same
  limits: if it does not finish, the phone keeps its file.
- **Admitted audio only.** A live packet counts only inside the record jobs' admitted source slices, so audio dropped by overlap trimming
  never matches. `enforce` strictly requires the intake's `wal_duplicate_source_v1` attestation for the current record revision and units.
  `shadow` alone may derive slices from committed jobs' authenticated `OMIRECORD1` manifests.
- **Verdicts.** `matched` (every packet of every file), `partial`, `unmatched`, `not_attested`, `no_live_packets`, `unsupported`,
  `over_limit`, `authority_refused` (owner, consent or privacy authority), `timed_out` (the 5 s deadline) or `check_failed` (logged with a
  static `reason=`).
- **Modes.** `RECORD_WAL_PACKET_DIFF_MODE` (`off` | `shadow` | `enforce`; code default `shadow`, any other value `off`; backend-sync only)
  and `RECORD_WAL_PACKET_DIFF_PERCENT` (uid cohort 0-100, code default 10, any other value 0). `shadow` changes no answer: only local packet
  reads run before `_covered`, and the network diff runs detached on `storage_executor` after it with zero HTTP wait. `enforce` answers
  `matched` exactly like proven coverage, after re-reading the generations of the live objects it matched; every other verdict falls through
  to the PCM check, so enforce only adds releases.
- **Memo fence.** The coverage memo key carries a `packet_diff_v1:` prefix and the coverage-wait ticket a separate version, so a miss
  recorded before enforcement never answers without the diff. A miss that follows `skipped_busy`, `timed_out` or `check_failed` is not
  memoized or ticketed. A copy that only its source-position proof may release is out of scope.
- **Bounds.** One verdict per process at a time (a busy slot counts `skipped_busy`), within 5 s, 48 MiB of manifests, 512 listed objects,
  128 Opus packs, 128 committed jobs and 600 GCS objects.

Metrics: `omi_record_wal_handoff_packet_diff_total{mode,state}`, `..._pcm_total{state,pcm}` (what the PCM check answered beside each
verdict), `..._audio_seconds_total{mode,outcome}`, `..._seconds_total`, `..._fetch_bytes_total`, `..._duration_seconds` and
`..._manifest_bytes`. See the [change note](changes/2026-12-09-record-wal-packet-diff.md), [unblock
note](changes/2026-12-14-record-wal-packet-diff-unblock.md), and [shadow windows
note](changes/2026-12-14-record-wal-packet-diff-shadow-windows.md).

`RECORD_WAL_ROLLOVER_S1_OWNER_KEY` ([signed](changes/2026-12-22-s1-rollover-owner.md))
and `RECORD_WAL_UNSIGNED_ROLLOVER_OWNER_KEY` ([unsigned](changes/2026-12-22-unsigned-rollover-replay.md))
default empty. Each takes one SHA-256 owner key.

### Mobile server-batch reconnect grace

For mono mobile `omi`/`phone` server-batch captures with a known device and client recording origin, `LISTEN_BATCH_RECONNECT_ENABLED=true`
(default false) holds a drained producer's conversation `in_progress` after transport loss. `LISTEN_BATCH_RECONNECT_GRACE_SECONDS=120`
(default, clamped to 1..120) bounds this hold. The durable quiet-check outbox admits normal finalization at the earlier of this fixed
deadline and the real quiet/calendar/day/span boundary. Explicit user/end provenance bypasses the grace. Switch-off refuses marked-row
resume, ends a drained hold on reconnect and rearms its quiet check due now; workers also ignore the stored grace while off. Active owners
drain and finalize at teardown on upgraded listeners. Unmarked sessions finalize on drop while off; the #25460 drop hold also requires the
switch (2026-11-17-drop-hold-regate.md).

`listen_batch_producer` is server-owned metadata: version, producer token, origin, session binding, phase, lease expiry, hard boundary,
drain proof, and optional fixed deadline. It contains no audio/transcript. Claim, renewal, drain release, quiet expiry and normal
finalization conflict on the same parent document. Only the current token may close the archive or release its lease. A window that
another socket of the same recording has already stored (a replaced connection, or a phone's native background socket) is accepted and
receipted while the recording is open and not deleted. It moves the audio bounds only over a pause of at most 120 s with no other
recording of the device and nothing deleted in between
([2026-12-25-late-window-from-another-socket.md](changes/2026-12-25-late-window-from-another-socket.md)).
A new socket never clears `server_batch_audio_closed`, a batch job ID, revision, generation or terminal status. Archive capture-session IDs
keep each socket's packs immutable; custody ACKs still require their committed receipts.

Keep the rollout flag off until readers and every listen pod run the new revision and all old sockets have drained: old listeners can bypass
producer tokens, so mixed active revisions are unsafe. Rollback: switch off on new binaries, drain their active sockets, wait >120 seconds
plus one observed reconciler period, verify zero marked in-progress rows, then roll back listen. Keep upgraded workers until outstanding
finalization work drains.

A phone that returns while its old connection still holds the recording waits instead of being refused at once:
up to 10 s, or 15 s while that connection says it is closing, then 1013 as before. `LISTEN_PRODUCER_WAIT_ENABLED`
(ops_kill, default on). It never shortens the holder's lease or takes over its token, and nothing is stored or
acknowledged before the claim succeeds. Only sockets with a `Dart/` user agent may wait, because the app gives each
packet to one socket; Android's background socket runs beside it and is refused at once. So is an app build before 1789,
which may count sound as delivered once it is sent. A holder that received
nothing for 5 s, asked through `listen_batch_producer.handover`, closes, stores its sound and releases, leaving
`last_packet_at`. The claim refuses held packets (`overlap`) unless the exact holder it waited for released, drained,
with its last packet and the stored end both before the new connection opened. At most 256 connections wait per
process, holding at most 512 KiB each and 16 MiB together. See [the change note](changes/2026-12-25-reconnect-wait.md).
Details, aggregate readback query and ramp:
[change note](changes/2026-11-16-batch-reconnect-grace.md).
