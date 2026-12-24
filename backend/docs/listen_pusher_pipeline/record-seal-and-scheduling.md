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
reader/completion release before enabling extended creation. Compatible readers
remain until accepted groups finish, including during rollback. Quota saturation
keeps ordinary admission; it does not take custody or add a capacity refusal.

Server-authored `upload_arrived_at` and `upload_entitlement` survive original
intakes and merged completion. Entitlement labels are only paid/trial/free/unknown.
`omi_batch_pipeline_created_units_total` counts first non-shadow unit admission;
`omi_batch_pipeline_upload_to_transcript_seconds` measures each accepted original
through first durable transcript publication. Select `timing_origin=""` for
request-arrival counts and latency. With a valid `X-Omi-Upload-Wal-Seal-Age-Ms`
and explicit hold state, iOS uploads also contribute to `timing_origin="wal_seal"`.
This includes device time from the oldest WAL's seal to send plus server time
from HTTP arrival through commit. The `app_platform` label is `ios` or `unknown`.
Its bounded `hold_state` label is
`none|bg300|fg_preview300|fg60|unknown`, with absent or unrecognized headers
reported as `unknown`. It covers ordinary and server-coalesced uploads.
`omi_batch_pipeline_inter_upload_gap_seconds` records
request-arrival gaps between accepted originals sharing the exact owner/session/
coalescing key, using already-read predecessor rows. Its closed labels are
`entitlement=paid|trial|free|unknown`, `freshness=fresh|backlog` and
`boundary=within_group|between_groups`. It emits only after commit; replays,
bypasses, missing/reordered clocks and final pauses without a next upload are
unmeasured. Between-group samples use the previous completed group's members;
retired/missing heads cannot supply history. It adds no database operations or
packing behavior. Both Cloud Run profiles and worker/sync forwarding retain it.
Privacy/binding/erasure checks and retention remain the
existing authority. See the [change note](changes/2026-11-17-tiered-upload-coalescing.md)
and [rollout/capability schema](../runbooks/batch-upload-coalescing.md).

## Partial finishes for retained recordings

Batch GPU compute admission returns partial receipts within a four-second server
budget, below the existing worker client's five-second timeout. Completed
decisions survive a slow dependency; unfinished and unreached leases receive
`retry_after: 30` without an allow or a policy hold. Evaluation remains serial
because fresh funding/fair-use checks do not reserve in-flight usage. Each
blocking substage uses the DB executor and exports identifier-free stage timing;
per-lease errors log only a bounded exception class. Cancellation cannot stop an
already running database RPC or commit: it may finish a conservative backfill
reservation or lease-fenced seal, but cannot grant unfinished work in the receipt
or schedule another substage. No worker image or attempt-refund change is needed.

Recording admission runs on its own serving loop, with a stop-aware 20-second
wait after each pass, independently of reconciliation and recovery dispatch.
Each pass selects the existing ten due `record_pending` rows and runs at most
four admissions concurrently, so a slow partial inventory does not serialize
the other selected recordings. All workers finish before the next pass starts;
the existing intake transactions and partial-generation CAS remain authoritative.
`event=batch_drain_pass` reports selected `row_count`, observed `partial_count`
and elapsed `seconds`, without recording identifiers. Shared executor contention
and the slowest admission can still extend a pass; the interval is not an SLA.

[ADR 0007](../adr/0007-partial-retained-recordings.md) separates availability from
complete-tail proof. Repair may mark a completed, batch-owned recording partial
after 1,800 seconds when complete proof refuses its tail or size budget. Fresh
producer inventory is still required. A live or unidentified producer waits
for its own drain or the existing death proof, without an age expiry. The
transaction rechecks the current row, pending job, deletion/tombstone/PCS and
privacy generation. Custom-STT/BYOK rows remain excluded. No audio is deleted.

`record_audio_partial` carries a closed reason, upload revision, finish time,
generation and applied generation. `record_audio_closed` stays false. The
separate partial barrier must match the upload revision and have no pending
producer tokens. A late producer's clean close cannot upgrade this receipt to
complete. `RECORD_AUDIO_PARTIAL_ENABLED` is on unless explicitly `false`; off
stops new partial finishes and continuation admission, preserving accepted jobs.

The existing record-pending drainer owns an encrypted, generation-pinned plan.
Partial units are at most 300 seconds and 256 references; bindings stay at most
128 siblings. Pages advance only after their content ledger is durably complete.
The continuation and sample coverage use the same transactional privacy fence
and recorded payer policy as ordinary batch work. The source snapshot and
coverage are bounded at 8,192 entries, and the encrypted plan at 8 MiB. Exceeding
a bound retries with audio retained; it never truncates a listing or manifest.

An active page uses the existing one-minute reconciliation cadence. After a
generation completes, inventory is listed at most hourly (including retry after
a listing failure). After 24 hours without a changed inventory, the coordinator
enters `partial_retired`; no audio or plan is deleted, no completion/TTL receipt
is created, and the conversation remains partial with `record_audio_closed=false`.
Retirement increments the closed `outcome=retired` rerun counter once.
A later producer upload that increments `record_upload_revision` lets the
existing repair pass refresh the partial barrier and reopen the coordinator,
retaining prior coverage. A storage-only late arrival without that revision
signal is **not automatically picked up after retirement**; operator recovery
must rearm it under a separately authorized repair. Ordinary repair does not
restart an unchanged retired coordinator. Each five-minute repair attempt reads
the coordinator and, for a partial coordinator, its row before producer inventory.
A matching partial barrier skips inventory entirely: zero producer-inventory
reads per unchanged row per day (288 attempts), including retired rows. A changed
upload revision still requires fresh producer inventory before transactional rearm.
A changed
storage inventory creates a new generation only after the prior generation
settles. It subtracts actual recognized source-frame coverage, including gaps
inside earlier padded units, and sends only newly stored audio to the normal
worker. No duplicate speech usage is charged for the previous frames. Replayed
pages share immutable content identities and projection receipts. Every partial
pass, including the first, preserves existing text, IDs, translations and user
edits. Incoming sentences are added only in empty spans: any overlap or
ambiguous stored alignment keeps the original text and omits that new sentence.
Incoming partial alignment must be valid both before and after shifting to the
conversation clock, even for an empty initial transcript; negative offsets are omitted.
Recorded BYOK policies are refused before plan/audio reads and again at atomic
intake, including late generations; initial refusals and continuation outcomes
have closed counters. Discard is rechecked before reads and at atomic intake.
An applied-generation
receipt replaces the prior partial result while remaining explicitly partial.

The conversation API exposes optional reason/generation metadata; existing
clients render the available transcript with their current UI. The paired seal
census selects only the partial receipt's version, reason and generation fields,
counts partial/applied/pending and unprovable separately, and excludes explicit
partial finishes from unfinished. Old rows retain their classification. The
lead installs the collector patch with the release; no hard-3 threshold changes.

Closed metrics: `omi_record_audio_partial_reruns_total{phase,outcome}` on the CPU
serving process; the repair log metric `omi_record_audio_partial_finishes` by
reason. Repair row/pass logs include partial counts separately from complete
seals. These are observed transitions; the durable marker is the census.

Release order: keep `recordSealRules.partialEnabled=false` until every old
pusher has drained. Roll pusher first; require rollout completion **and** an
authoritative PodList with zero old-image pusher instances, including terminating
instances (ready-only counts are insufficient). Roll all CPU admission/projection
hosts and API, then the batch worker and repair image. Only then enable the
existing partial switch for new repair Jobs. Existing Jobs retain startup env;
wait for or stop every old/previously enabled repair Job before that step. The
lead owns these operations and records counts and release identities without
printing workload names or environment. A later complete proof still does not
upgrade a partial row; held pages still use the existing operator redrive path.

## Retained seal proof rules

`RECORD_SEAL_REPAIR_FRESH_ENABLED` defaults true (`false`, `off`, or `0` disables
it). The repair coordinator borrows up to half of its existing slots for
newest-first `record_pending` jobs enqueued 60 seconds to two hours ago, polling
the live head every 15 seconds independently of the saved sweep frontier.
Fresh attempts and ordinary backlog loans have a 90-second limit; fresh retry
spacing is 120 seconds. Pending-job discovery retains half the original worker
budget, its urgent deadline ordering and its ordinary-job reserve. Conversation
discovery retains the other half plus unused job capacity. The checkpointed
initial worker group starts before fresh borrowing, and idle fresh capacity
returns to backlog work. With one worker the existing
sweep runs alone. Successful fresh seals atomically set `available_at=0` so
intake's due query sees them before ordinary retry wakes. Admission still checks
the sealed barrier, retained audio, privacy generation, and provider policy.
The seal transaction preserves live intake claims. Serving intake certifies its
own retry clock only while fresh repair and dead-letter handling are enabled;
disabled flags add no retry marker, and claiming removes any old marker.
The CronJob uses minute ticks with `Forbid`, bounding scheduled restart gaps
without overlapping repair pods. Disable the switch and restore
`recordSealRepair.schedule="*/5 * * * *"` to restore previous scheduling.

Retained admission and seal repair keep the earlier retained object's bytes on
divergent overlaps and reference only the later object's uncovered tail. The
manifest reader verifies each complete decoded source digest and reads those
same frame slices; it never reorders or re-resolves overlaps. An overlap larger
than the previous object's full PCM span still refuses. Decode, checksum, size, reference,
unit, finish and tail checks remain required; tail tolerance stays 0.1 seconds.
`RECORD_SEAL_OVERLAP_TRIM_ENABLED=false` restores byte-equality refusal. A short
singleton last-object precheck defers to the full walk for multi-object rows,
because a contained final object need not reach the union end.
[Fixed slices](changes/2026-12-18-record-read-cost.md) can prove a short
tail before download. Possible successes still require
[verified reads](changes/2026-12-15-listed-gcs-reads.md).
Chunk starts are quantized once to the first capture's 16 kHz sample grid;
overlap trimming and manifest placement use that same boundary, including
half-frame ties.
After a partial trim, the next overlap is checked against the full previous
object span, retaining the earlier accepted bytes within that span. A wholly
covered object does not replace this comparison history.

`RECORD_TOKEN_LEASE_MODE=off|shadow|serve` defaults off; shadow records leases
without changing seal decisions. Serve honors `RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT`
(default 0) with salt `record-token-lease`. Only observed custody appends and
frame batches renew `last_signal_at` / `lease_expires_at` / `signal_source` inside
the existing token map. `RECORD_TOKEN_LEASE_SECONDS` defaults 3600 (1800–7200).
Registration also persists `append_late`, so a committed registration whose reply
is lost returns the same late observation. Manifest admission renews custody-source
tokens only in the serve cohort; it cannot extend frame-producer leases or fail
shadow requests. A failed pusher registration remains an abandonment candidate,
not a committed registration eligible for renewal. Metadata renewal failures do
not interrupt frame storage or close the live socket.
Exact custody tokens additionally cover the backend-sync request timeout from
`config/cloud_run_request_timeouts.json` plus `CUSTODY_REQUEST_MARGIN_SECONDS`
(300s), giving a 3900s minimum; frame leases keep the configured duration. The
production sync overlay explicitly pins `--timeout=3600s`, passed through the
production deploy action; its rendered flags must match the lease timeout config.
Stock tokens use a fixed `RECORD_TOKEN_LEASE_DEPLOYED_AT` serve-enable epoch. Stock lapses by enable + lease; retry wakes and refusal
stamps cannot extend it. Only explicit server-observed activity renews it. Lease lapse never substitutes for retained-tail
proof. Custody uploads first acquire an exact fence and bump revision only after
durable acceptance; failed/refused uploads clear only that fence. Intentionally
disabled archives do not advance the revision or schedule recovery; any already
acquired fence is cleared. A serve-created
podless custody fence retains its own lease exit in off/shadow; accepted bytes
still schedule recovery after a mode rollback.
An accepted durable append whose exact fence was lost records a revision bump
and partial continuation transactionally, with an idempotent per-request receipt
under the conversation's `record_custody_recoveries` subcollection. Privacy gates
remain authoritative. Normal finish writes the same terminal per-upload receipt
inside the revision transaction, so an ambiguous committed finish retries without
a second bump or continuation. The receipt retains the late decision and winning
completion attempt: a lost commit reply still counts once, while a separate finish
replay stays read-only and adds no late-append count. Before creating any new receipt,
finish and committed-fence recovery enroll the account/privacy authority in the
same transaction, including refused uploads and paths that need no continuation.
Receipts expire after 24h through the active repair CronJob, using their existing
server `recorded_at`; only receipt metadata is deleted. A nonempty deliberately
selected archive subset is durable acceptance, while an archive exception is a
refusal. Closed/partial WAL retention validates both datetime bounds before IO;
an unfinished row preserves the upload route's ordinary response. Before staging, an upload with
only `recording_session_id` resolves its user-scoped conversation through the same
resolver as record admission and fences that target. If the session does not
resolve, the original archive/admission response remains unchanged and there is
no custody append for an unknown target. Captured native input pins
`record_input_upload_revision` on its jobs while lease observation is enabled.
A newer append schedules partial continuation regardless of conversation status;
uncaptured admission reads the current revision and CAS-validates it after staging.
Separate continuation jobs enter `record_recovery_waiting` until the original
ledger/publication is complete. Old worker images cannot schedule that state.
The active repair CronJob and current workers CAS-promote it to `record_pending`
independent of lease mode, checking privacy again; old-image rollback retains the obligation until a current
worker returns. Original work and projection bindings are not rewritten.
Frame late-append counting follows successful durable window/object commit.
Producer Helm env bindings use the shared runtime ConfigMap; Cloud Run and that
ConfigMap render the same protected-environment `RECORD_TOKEN_LEASE_*` input
vector with off defaults. Roll every producer before setting the separately typed
repair vector to serve; the first serve-enable epoch stays pinned.
Custody late-append accounting observes the post-storage renewal/finish transaction
in shadow, non-cohort and serve requests, including throttled renewals. Each
request retains every durable-file observation through transaction retries and
counts once only after accepted storage; serve receipts preserve that decision
without another count on finish replay. No pre-storage row snapshot controls the counter.
This includes a new pusher session's first durable frame when an older token on
the still-open row has lapsed; registration alone never increments the counter.
The active repair CronJob exports the sampled oldest-unsealed age and child
probe counters on `/metrics`, scraped every 15s, without enabling the idle worker.
Memoized waits do no token IO; observed append heartbeats coalesce to lease/2. Serve-only frames
after complete seal re-open the row and use the existing partial continuation
for interior gaps. Late WAL holes are retained create-only for that same worker;
raw audio stays retained. See the [review fixes](changes/2026-11-09-token-lease-review-fixes.md).
See [rollout and rollback](changes/2026-11-09-record-token-lease.md).

Only the independent repair job opts into retrying `record_upload_failed` rows.
`RECORD_SEAL_UPLOAD_FAILED_REPAIR_ENABLED=false` disables that rule. After full
proof of retained audio and dead producers, repair clears the failure flag and
seals in the same transaction, fenced by the unchanged row, job and upload
revision. Every failure mark increments `record_upload_revision`, including a
repeated mark while the flag is true; inline finish and the sweeper still refuse
the flag. Repair emits the closed `upload_failed_cleared` disposition and the
numeric `trimmed_divergent_overlaps` row field, with no source identifiers.

Worker chart `recordSealRules.overlapTrimEnabled` and
`recordSealRules.uploadFailedRepairEnabled` are independent default-on rollback
controls. Keep the existing repair and sweeper kill switches. Roll the worker
image and CPU admission backend for overlap agreement, and roll all pusher
failure-marker writers before allowing failed-row repair. Old writers make a
repeated mark a no-op, which cannot fence a repair. For a staged rollout set the
upload-failed rule off until the writers have drained, then enable it in the
chart. New Jobs take the chart env; stop active repair Jobs for immediate rollback.
Overlap rollback must also set `RECORD_SEAL_OVERLAP_TRIM_ENABLED=false` on every
CPU admission role. It is declared in both listen charts and the Cloud Run
runtime manifest. In prod the listen value is a literal in
`prod_omi_backend_listen_values.yaml`: change it by a reviewed PR and listen deploy,
because the chart refuses any `privateEnv` overlay once `privateSecretEnv` is set (#25660).
In dev the `privateEnv.RECORD_SEAL_OVERLAP_TRIM_ENABLED=false` override still emits
exactly one env entry. Apply the same false value to CPU roles
and worker `recordSealRules.overlapTrimEnabled`; a worker-only override does not
roll back CPU admission. Environment-only revisions can retain the same image.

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

[Inventory overflow](changes/2026-12-18-inventory-overflow.md) retries after
60s, 5m at 10m, daily past 1h. `RECORD_DRAIN_INVENTORY_BACKOFF=off` restores
60s; rows already deferred stay 24h unless `available_at` resets. Compare [admission retries](changes/2026-12-11-audio-discovery-admission.md)
with [retained reads](changes/2026-12-16-retained-gcs-fragments.md).

### Held staging input expiry

`BATCH_INPUT_EXPIRING_ENABLED` defaults on via `config/refactor_modes.py`;
`false` is the kill for new day-59 transitions in the existing held sweep.
The transition applies only to inputs under `session-staging/`, the one prefix the
bucket still deletes by age. Every other held or parked input is kept and stays
releasable at any age (#27930, `input_retention.age_deleted`).
Eligible GPU-quarantined and assignment-held staging inputs use `audio_staged_at`
for replacement objects with a finite positive numeric clock, else `enqueued_at`
as the earlier admission/staging proxy, including when the replacement clock is
present but malformed. Two unusable clocks never authorize `input_expiring`.
Exact-bundle repair stamps the new object time without changing original enqueue.
The kill is explicitly true in base/prod runtime bindings and listen/worker charts. At 59 days the job retains its audio,
results and paid history as `state=dead`, `dead_letter_reason=input_expiring`,
with `input_expiring_at` and `input_expiring_leg` (`gpu`, `assignment` or `allowance`).
Before the ordinary held name page, two indexed urgency streams (legacy enqueue
and current restage clocks, limit 128 each) use independent age cursors. The
restage-clock composites are declared in the index registry and generated
manifest; index readiness precedes rollout. No legacy backfill, record-pending
or sweep cadence change is involved. The existing
`BATCH_HELD_DEAD_LETTER_ENABLED` sweep kill also remains effective.

The existing `failed/batch_artifact_missing` upload wire shape and exact-bundle custody-repair protocol carry needs-attention and GPU re-upload; legacy readers retain their custody-safe response. Checked operator GPU requeue or target-restorable assignment release is the manual exit, even with the new kill off; polling and nightly held-expired redrive never reopen it. `omi_batch_held_oldest_age_seconds{leg="staged_input"}` warns above 51 days with fresh sample evidence only for `age_deleted` (`session-staging/`, indexed via `input_age_deleted == True` at job write time) held inputs, excluding kept `owners/` audio; both thresholds derive from the 60-day staging lifecycle ([runbook](../runbooks/held-staging-inputs.md)). `omi_batch_staged_input_clock_invalid_total` counts malformed clocks in bounded samples and held sweep pages (not a distinct-row census), and an unusable clock on an `age_deleted` input sets `omi_batch_timeliness_scan_truncated{leg="staged_input"}` to 1.

## Recent record post-seal scheduling

`RECORD_SEAL_WAKE_PRESERVED_ENABLED` and `RECORD_FOLLOWUP_WAKE_ENABLED`
default on. Explicit false/off/0/no disables either independently. A concurrent
seal wake survives an intake refusal, and eligible recent single-unit native
records wake the existing bounded follow-up slots. These paths and all stage
clocks operate independently of the staged notes and fresh-merge features.

`RECORD_NOTES_EAGER_ENABLED` and `RECORD_FRESH_MERGE_ENABLED` default off in
code and are explicitly false on dev/prod CPU runtime bindings. With notes off,
admission writes no completion owner and projection uses the existing per-unit
settle path, even for an earlier completion marker. It creates no fallback or
producer revision obligation. Both delivery adapters apply the new producer
fence only to obligations carrying cut-2 producer metadata; ordinary settle
obligations retain their existing delivery, including dormant receipt reuse.
With notes off, pre-existing producer maps are also ignored by both delivery adapters.

With fresh merge off, the sibling guard returns before reading predecessors,
and the sibling bypass query is never used. Merge selection is the main path,
including ordinary ready suffixes behind quarantined units. Enabling cut 4
activates the sibling guard and its bounded independent-record bypass together.
The recording end is retained in `record_finished_at` independently of both
staged flags. No privacy, custody or provider backlog gate changes.

Ramp cut 2 only after the lead has end-to-end evidence for lease-mode-off
revision snapshots, reopen/reseal/projection delivery, canonical processing
holds and the paid-run bound, then explicitly sets true on CPU readers.
The current opt-in lease-off path is a known blocker: its producer revision is
missing. Ramp cut 4 only when every CPU and GPU merge writer is at a verified
sibling-guard image, then explicitly set true on the admission/merge readers.
No GPU image roll is authorized tonight. GKE image-only rolls with absent env
keep both staged cuts off; cuts 1 and 3 stay on. Existing explicit true live
values must be read back and removed or set false before that staged rollout.

[Measurement, costs and verification](changes/2026-11-14-record-post-seal-latency.md).

Stage timestamps reuse existing writes: `record_sealed_at` on the conversation
at actual barrier closure (pusher/repair/orphan); `record_intake_claimed_at` on
the pending claim and every admitted sibling; `record_ready_at` at admission
after staging; `record_first_leased_at` at the first GPU lease. No historical
seal times are inferred. Retry leases preserve the first lease timestamp.
Instrumentation adds zero Firestore reads and zero document writes. The Home
list field projection includes the existing `notes_written_at` timestamp.
`omi_record_notes_to_home_read_seconds` records a Home-ready row's first
observation per process/notes revision (bounded local dedupe, 8,192 entries).
It measures backend row observation, including time until a Home list request;
it cannot establish phone rendering or a globally unique first observation.
The metric has no account or conversation labels and performs no database IO.

Size-rollover output sets prepare at most 128 notes outbox rows per completion
pass. A non-final pass checkpoints prepared canonical IDs on the existing
content ledger and leaves ready receipts discoverable. Completion replay skips
those IDs, so a restart cannot multiply notes revisions. This adds one ledger
write only for each non-final group in a recording with over 128 distinct
output conversations; the usual single-output path is unchanged.

Notes hold checks reuse the canonical conversation rows already read by content
completion's visibility/redirect walk. They do not request full-row exports
from the privacy guard, preserving its decision-only cache contract. A known
input-upload revision that differs from the current sealed revision retains
the ordinary settle policy. Privacy, generation and account fences still run
in the completion transaction before any notes writes.

The first-lease clock uses wall time inside the committing lease transaction,
rather than the pull call's possibly older start time. Historical retries or
admission-refunded rows lacking an original lease clock remain unknown; this
instrumentation never invents their first lease timestamp.

The Home histogram admits only recordings ended within 30 minutes and notes
written at or after that end. Old Home history, untrusted/future end clocks and
prior in-recording notes do not contaminate the post-seal latency cohort.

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

`RECORD_WAL_HANDOFF_ENABLED` defaults **on** (`ops_kill`, SCA-5807); false/0/off/no
refuses new handoffs through the existing strict coverage path. Admission is
limited to consented `batch_live_v1` owners with matching source/device and a
fresh privacy/deletion fence. It does not enable token leases or provider work.

Before negative coverage memos or decoding can discard upload paths, every
original file is validated and retained create-only under
`record-wal/{uid}/{conversation_id}/`. A versioned, all-file receipt pins its
plaintext digest/size/name, codec/time, object generation and stored checksum.
The same transaction advances the record upload revision and creates stable
per-file obligations and outbox wakes. A rebundled file reuses its obligation.
Outstanding receipts, work and originals have **no routine TTL**; explicit
privacy erasure overrides retention, including pre-receipt object orphans.

Acceptance uses the existing **202** contract with a stable `bp_wh_` polling
handle. Status stays `processing`, reason `source_alignment_pending`, with a
five-minute polling hint. Phase 1 never returns completed or the empty covered
200 for these originals, never creates an STT reservation, and never treats an
old native job's completion as this upload's disposition. Shipped clients retain
their local files at 202. Admission rollback preserves accepted receipt readers,
status, erasure and outstanding work. Keep a receipt-capable artifact serving
until all obligations have settled; an older artifact cannot interpret them.

The existing fleet timeliness sampler exports
`omi_record_wal_handoff_pending_files` (exact indexed count), `omi_record_wal_handoff_oldest_age_seconds`, and the last successful
sample timestamp. An unavailable sample exports unknown values, never a healthy
zero. Answer counters have only `accepted`, `replayed`, and `refused` outcomes.
The exact `omi_record_wal_handoff_pending_bytes` gauge includes conservative
storage reservations and crash-orphan attempts across both stage namespaces.
`omi_record_wal_handoff_capacity_refusals_total` has only `owner`/`global` scope
labels. New files reserve capacity before object writes: defaults 256 MiB/200
files per owner and 4 GiB/10,000 files globally, configurable via
`RECORD_WAL_PENDING_OWNER_BYTES`, `RECORD_WAL_PENDING_OWNER_FILES`,
`RECORD_WAL_PENDING_GLOBAL_BYTES`, `RECORD_WAL_PENDING_GLOBAL_FILES`. Quota
exhaustion returns the original strict 503; retries reuse reservations, and only
completed privacy erasure releases phase-1 capacity. Both purge flows sweep all
conversation-prefix generations and crash orphans in the configured private
archive bucket before releasing metadata/quota. See the [dated rollout and
capacity contract](changes/2026-11-15-record-wal-handoff.md).
No metric label contains an identity. Custody acceptance alone proves no
recovered speech.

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

Decode, features and record reads share one budget per upload (256 MiB, 8
objects, 30 s of wall clock); running out is `check_failed`. Calibration on public LibriSpeech pairs through real Opus
(`backend/testing/record_wal_settle_calibration.py`): no false rejects on 176
true pairs, no false accepts on 279 unrelated pairs, 1 of 44 replaced
one-second stretches accepted; a 60-150 ms tail replaced at the very end of an
otherwise matching unit passes (known limit). Quiet windows need no record
audio.
Outcomes: `covered`, `speech_outside_record`, `record_quiet_where_wal_speech`,
`record_audio_differs`, `speech_too_short_to_prove`, `no_record_units`,
`check_failed` (never memoized; uncovered outcomes are memoized under the
coverage-wait key with an `envelope_v2:` prefix).

- **Covered:** with every exact original already committed, one transaction
  re-checks owner authority, the privacy generation and data protection level,
  marks each pending obligation `settled`, drops its outbox and pending-since
  fields, releases its capacity reservation and stamps the bundle `settled_at`.
  The route answers the empty covered **200**, and status for the `bp_wh_` handle
  answers `completed`, reason `source_alignment_settled`. Originals stay
  retained (no routine TTL; privacy erasure still deletes them and releases
  nothing twice). A wrong covered answer can cost transcript, never audio.
- **Uncovered, record closed:** the route returns the retryable coverage
  **503**, including on a memo hit. The server originals, pending obligations
  and capacity reservations remain held. A retry reuses them and rechecks
  coverage once the memo expires or the record units change. Existing
  `bp_wh_` status readers continue to serve persisted receipts.
- **Record open, or closed with a unit not yet committed:** never settled
  (`deferred_open_record`, `record_jobs_pending`). Without a prior handoff the
  upload takes the existing strict path, unchanged: an exact byte match still
  aliases, anything else gets the 503 that keeps phone custody. With one, the
  route answers that 503 directly. Either way the phone's retry settles once
  the record is closed and committed.
- **Source positions present:** the route runs position proof reads only for
  uploads in the active position settlement cohort. A positioned upload whose proof settles is
  answered by that proof before this check. When the proof is in settle mode
  but did not settle, or found a conflicting span, the envelope check never
  runs and never settles
  (`position_proof_required`). With a prior handoff the route answers the
  pending 503. Without one the upload takes the existing strict path,
  unchanged: only a byte-identical match against committed record audio can
  alias and answer covered; anything else gets the 503 that keeps phone
  custody. A failed position proof never reaches an envelope settlement.
- **Other filename layouts:** uploads whose names lack the structured
  handoff header take the strict coverage path. Structured headers still
  require valid frames before the handoff can commit.
- **Partially covered bundle:** every file of the bundle must be covered; one
  uncovered file keeps the whole bundle held and the phone copy unreleased.
- A privacy or authority change between handoff and settlement leaves the
  files held.

The phone retains and retries uncovered WALs. Server-side transcription of
uncovered spans (phase 2b) is not built; until it is, the switches stay off in
production.

**Shadow.** `RECORD_WAL_SETTLE_SHADOW_PERCENT` (default 0; 1/10/50/100 on
backend-sync only, anything else 0) runs the v2 proof read-only on uploads the
strict path refused for a closed, committed record, and counts
`omi_record_wal_settle_shadow_total{v1,v2}` (v1 is the level rule alone) with
fetch bytes and seconds. It writes nothing and changes no answer; percent 0
performs no fetch or decode; one shadow runs per process at a time (others
count `omi_record_wal_settle_shadow_skipped_total`) with a 10 s wall clock.

`omi_record_wal_handoff_settlements_total{outcome}` counts settlement outcomes
(plus `memo_uncovered`, `deferred_open_record`, `record_jobs_pending`, `position_proof_required` and `write_failed`), and
`omi_record_wal_handoff_settled_speech_seconds_total` the speech the record
already heard. Transcribing uncovered gaps of held originals is not built yet;
they hold capacity until erased. See the
[settlement change note](changes/2026-11-30-record-wal-handoff-settlement.md)
and the [retry and proof gating follow-up](changes/2026-12-08-record-wal-settlement-retry.md).

### Native record WAL packet-hash diff

Before the strict path's decoded-PCM comparison (`_covered`) on a fresh check of a first copy from a known device, `utils/batch_pipeline/record_wal_packet_diff.py` hashes every Opus packet of every uploaded file (no decode) and diffs it against the conversation's Opus `raw-live/` packs through their `audio-custody-manifest-v1` per-packet SHA-256 (skipping derived/decoded `pcm16le`/`flac` objects and unframed zero-sample diagnostic rows while verifying every live byte and strict check on every selected Opus pack). A packet matches only by identity: equal (SHA-256, duration, size) to the live packet at a unique position placed by an anchor of four distinct consecutive digests or by one diagonal step from a placed neighbour, with all placements strictly increasing and time-contiguous, and no live packet claimed twice. A live packet counts only inside the record jobs' admitted source slices: the intake's `wal_duplicate_source_v1` attestation while it names the current record revision and units, or, in `shadow` mode only when absent on a non-coalesced closed record whose jobs are all `committed` without `live_receipt_overlap_samples`, check-time slices derived from each committed job's AAD-authenticated `OMIRECORD1` manifest (`ArtifactStore.load_record_source_table`, admitting `raw-live/` slices and shadow-only `chunks/` 48 kHz capture windows with zero `chunks/` GCS reads). `enforce` strictly requires explicit intake attestation (`wal_duplicate_source_v1`). Overlap trimming can leave live audio the record does not use, and that audio never matches. The verdict is `matched` (every packet of every file), `partial`, `unmatched`, `not_attested` (no current attestation or authoritative committed-job slices; nothing is read), `no_live_packets`, `unsupported` (a file the reader cannot split into Opus packets), `over_limit` (a byte, object, pack, job, slice or packet cap), `authority_refused` (owner, consent or privacy authority), `timed_out` (the 5 s deadline) or `check_failed` (read or integrity failure, logged with a static `reason=`), with matched and unmatched seconds and the unmatched packet runs per file. It writes nothing and never raises.

It runs before the PCM check because that check's decode removes the staged upload files; a diff placed after it would read nothing. In `shadow` mode, only local staged WAL packet reads run before `_covered`; the network Firestore/parallel-GCS diff runs detached on `storage_executor` after `_covered` with zero HTTP wait.

`RECORD_WAL_PACKET_DIFF_MODE` (`off` | `shadow` | `enforce`; code default `shadow`, any other value `off`; backend-sync only) and `RECORD_WAL_PACKET_DIFF_PERCENT` (uid cohort 0-100, code default 10, any other value 0) select it. `shadow` counts the verdict and changes no answer: the PCM check runs as today. `enforce` answers a `matched` verdict exactly like proven coverage (content alias, durable status) without fetching or decoding the record, after re-reading the generations of the live objects it matched against; every other verdict falls through to the PCM check, so enforce only adds releases. Its coverage memo key carries a `packet_diff_v1:` prefix and its coverage-wait ticket a separate version, so a miss recorded before enforcement never answers without the diff, and a miss that follows `skipped_busy`, `timed_out` or `check_failed` is not memoized or ticketed at all. A copy that only its source-position proof may release is out of scope. `off` does no packet work. One verdict runs per process at a time (a busy slot counts `skipped_busy`), within 5 s, 48 MiB downloaded manifest bytes, 512 listed objects, 128 Opus packs, 128 committed jobs and 600 GCS objects. Metrics: `omi_record_wal_handoff_packet_diff_total{mode,state}`, `..._pcm_total{state,pcm}` (what the PCM check answered beside each verdict), `..._audio_seconds_total{mode,outcome}`, `..._seconds_total`, `..._fetch_bytes_total`, `..._duration_seconds` and `..._manifest_bytes` (kept by the backend-sync scrape's `record_wal_handoff_.*` rule). See the [change note](changes/2026-12-09-record-wal-packet-diff.md), [unblock note](changes/2026-12-14-record-wal-packet-diff-unblock.md), and [shadow windows note](changes/2026-12-14-record-wal-packet-diff-shadow-windows.md).

`RECORD_WAL_ROLLOVER_S1_OWNER_KEY` ([signed](changes/2026-12-22-s1-rollover-owner.md))
and `RECORD_WAL_UNSIGNED_ROLLOVER_OWNER_KEY` ([unsigned](changes/2026-12-22-unsigned-rollover-replay.md))
default empty. Each takes one SHA-256 owner key.

### Mobile server-batch reconnect grace

For mono mobile `omi`/`phone` server-batch captures with a known device and client
recording origin, `LISTEN_BATCH_RECONNECT_ENABLED=true` (default false) holds a drained
producer's conversation `in_progress` after transport loss.
`LISTEN_BATCH_RECONNECT_GRACE_SECONDS=120` (default, clamped to 1..120) bounds this
hold. The existing durable quiet-check outbox admits normal finalization at the
earlier of this fixed deadline and the real quiet/calendar/day/span boundary;
dispatch and processing retain their existing queue latency. Explicit user/end
provenance bypasses the grace. Switch-off refuses marked-row resume, ends a drained hold on reconnect and
rearms its quiet check due now; workers also ignore the stored grace while off.
Active owners drain and finalize at teardown on upgraded listeners. Unmarked
sessions finalize on drop while off; the #25460 drop hold also requires the switch
(2026-11-17-drop-hold-regate.md).

`listen_batch_producer` is server-owned metadata: version, producer token, origin,
session binding, phase, lease expiry, hard boundary, drain proof, and optional
fixed deadline. It contains no audio/transcript. Claim, renewal, drain release,
quiet expiry and normal finalization conflict on the same parent document. Only
the current producer token may publish audio bounds or release its lease.
The producer closes the archive during normal capture. A new socket never clears `server_batch_audio_closed`, a batch job ID,
revision, generation or terminal status. Archive capture-session IDs keep each
socket's packs immutable; custody ACKs still require their committed receipts.

After a Go upload moves a recording into processing or completion, the active
producer may stamp its first committed window if the first-frame mark exists,
both bounds are absent, the archive is open and the same finalization generation
is queued or leased. The stamp preserves the recording clocks and lifecycle.
A later pack cannot extend sealed bounds.

When words arrive first, the finalizer yields without spending an attempt or
running enrichment. After ten minutes from the first archive wait, the current
lease may close a still-missing window in a transaction with the recording.
A concurrent stamp wins a fresh registration check. If close wins, saved words
proceed to notes. Received audio with a closed archive and no bounds remains
identifiable for repair. A late first stamp is refused and earns no custody
receipt. Audio-only recovery retains its own recheck schedule.

Keep the rollout flag off until readers and every listen pod run the new revision
and all old sockets have drained. Old listeners can bypass producer tokens; mixed
active revisions are unsafe. Release enables/expands through its train, Quality
reviews the clean metrics, with a proposed 2026-11-20 completion/review. Rollback:
switch off on new binaries, drain their active sockets, wait >120 seconds plus
one observed reconciler period, verify zero marked in-progress rows, then roll
back listen. Keep upgraded workers until outstanding finalization work drains.
Details, aggregate readback query and ramp:
[change note](changes/2026-11-16-batch-reconnect-grace.md).
