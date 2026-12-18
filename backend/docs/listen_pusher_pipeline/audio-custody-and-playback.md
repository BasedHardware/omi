# Audio custody and playback

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

## Pusher playback inventory manifest reuse

The 8 MiB per-process inventory cache expires after 120 seconds, or 900 with
`PUSHER_INVENTORY_MANIFEST_LONG_TTL_ENABLED=true` (enabled in prod). Other switches below default on.
Reuse requires `PRIVATE_SYNC_INVENTORY_MANIFEST_BODY_CACHE_ENABLED` and
`PRIVATE_SYNC_LISTED_MANIFEST_READ_ENABLED`. With `PRIVATE_SYNC_LISTED_BODY_REUSE_ENABLED`,
fresh, strict and deadline-bound inventory can reuse verified bodies after a unique current LIST
matches owner, bucket, name, generation, metageneration, size, encryption and checksum.
Decryption, checksum, frame, media and gap checks still run. Disabling restores Pusher's
conditional metadata GET and bypasses reuse for fresh, strict and deadline-bound reads.
`PRIVATE_SYNC_COMPACT_MANIFEST_REUSE_ENABLED` compresses standard bodies, keeps enhanced bodies
encrypted and allows retained decode to reuse a body after its own unique per-pack LIST.

`BATCH_COLDLINE_DECODE_REUSE_ENABLED` reuses verified lengths and hashes after fresh versioned
listing in a 4 MiB per-process memo without audio. Overlaps and seal tail prechecks still decode.
`PRIVATE_SYNC_ADMISSION_REUSE_ENABLED` checks a unique manifest by version instead of listing per fragment.
Framed and receipt reads reuse encoded bodies after metadata reload. Coldline fragments over
30 days old reuse verified length and digest only with matching media and manifest versions.
`BATCH_COLDLINE_FRAGMENT_REUSE_ENABLED` also allows 4 MiB of pinned object bytes
per walk for repeated fragments. Each still resolves frame evidence and compares actual overlaps.
Disabling either Coldline switch restores independent fragment downloads.
`BATCH_SOURCE_VERIFIED_METADATA_REUSE_ENABLED=false` also restores metadata reloads.
WAL release requires separate byte comparison. See the
[rollout and readback runbook](../runbooks/private-sync-inventory-manifest-reuse.md).

Four default-on Wave 1 controls cover playback LIST reuse, derived-bucket
discovery, private-sync metadata, and staging recovery metadata. Each
switch restores its preceding read path when set to false. See the
[Wave 1 runtime switches](../runbooks/private-sync-inventory-manifest-reuse.md#sca-4225-wave-1).

## Pusher receive work and committed projection capacity

Pusher counts frames actually received as `pusher_socket_frames_total` with
closed `kind` (`heartbeat`, `audio`, `control`, `invalid`) and `age_bucket`
(`<5m`, `5m_to_30m`, `30m_plus`) labels. Receive work is measured separately
for `record_begin`, `custody_commit`, `projection_enqueue`, `inline_finish` and
`drain`. Each wait crossing 300 seconds increments
`pusher_receive_work_stalls_total` once and remains visible in
`pusher_receive_work_stalled_handlers` until completion or cancellation.
`pusher_receive_work_duration_seconds` records completed waits; a closed drain's
observation follows its existing worker through process-owner handoff, including
a worker already blocked in projection when the socket closes.

`pusher_socket_closed_total` runs in a synchronous finalizer with closed reason,
age and `frames_seen` (`none`, `control_only`, `audio`) labels. It counts handler
exit after socket cleanup, not proof that TCP remained open during processing.
These five families add at most 225 series per emitting process, including optional
Prometheus creation timestamps. Two label-free process-close measurements add
three more series (228 maximum total):
`omi_pusher_record_close_abandoned_outstanding` counts abandoned metadata calls
until their futures settle, and `omi_pusher_record_close_outstanding_refusals_total`
counts admissions refused at the outstanding-call cap. Deadline and completion
race under the same admission lock, so a completed call cannot become abandoned
or decrement the gauge twice. Twelve never-settling calls can stop further close
progress in that process; the producer fences remain. This accepted bounded
behavior is observable rather than a trigger for age-based release.
The authenticated `/metrics` router and committed
`pusher-metrics` scrape configuration expose the complete families. Release
verification must still prove the serving targets are up and all seven families are
queryable; local exposition does not prove live scrape coverage.

After immutable custody commits, the receipt enters one owned pending projection
slot before ACK or queue waiting. The slot holds a reference, never PCM. The
receiver discards its committed window buffer before it waits; only the queue
capacity wait uses the existing 300-second receive-liveness budget. Expiry stops
frame admission and enters ordinary close/drain with the slot intact. Queue
release transfers the pending reference at the tail in capture order. Both
queued and slotted references participate in per-conversation drain proof before
producer tokens can clear. The same worker can transfer to the capped closed
drain owner; refused admission retains the durable producer fence and receipts.
Peer departure during custody ACK also follows this owned delivery path without
classifying the closed send as an application failure. Unknown commit outcomes
retain the fence and are never rerun by shutdown tail cleanup.

`PUSHER_STORAGE_PCM_BUDGET_MB` defaults to 0 (off), in MiB. Enabled values must
be at least 27 MiB so an idle live lane can admit the full 20 MiB socket window.
Positive values
apply non-blocking process-wide admission only to queued/running custody PCM
writes, with 25% headroom reserved for shutdown tails. Refusal submits nothing,
issues no receipt or opcode-203 ACK, preserves the original buffered windows
and frame checkpoints, and never closes the socket. The first live refusal
pauses that receive task immediately, probing non-waiting admission every 50ms
without reading another frame. The pause is cancellable; tails use the reserved
lane without waiting, and metadata operations stay ungated. Enabled windows cap
at 4096 checkpoints. Accounting faults fail open, are counted with bounded enum
reasons and rate-limited logs, and cannot reach socket failure handling.
Every unresolved owner stays fenced through failure, cancellation and ACK
departure; an earlier receipt never certifies a later buffered tail.
Record metadata and projection operations remain outside this admission. Flag 0
preserves successful wire bytes and storage dispatch/cancellation behavior; the
new unresolved-owner finalizer can still hold fences and defer inline finish
after genuine failures while the flag is off.
See the [byte admission runbook](../runbooks/audio-durable-outbox.md#pusher-pcm-storage-byte-admission-default-off).

`PUSHER_PROJECTION_QUEUE_WAIT_BOUND_ENABLED=false` restores unbounded capacity
waiting for new sockets. Ownership, measurements and ACK classification stay
active. Unset or malformed values keep the deadline on. No wire capability or
listen change is required, so old listeners and new listeners work during a
mixed rollout; old pushers retain their existing behavior until replaced. Quiet
sessions without a queue wait are unaffected. There is no audio-idle reclaim or
age-based token release. Production share of handlers retained by this mechanism
remains unknown until these measurements are deployed.

## Durable audio outbox (default on)

Consented raw capture and pusher PCM require immutable media plus a
generation-pinned frame manifest before relinquishing custody. Listen gates
transcript commits and pusher sends on its archive barrier. Pusher queues
bounded durable references; overflow applies backpressure or flushes an older
projection without deleting its archived bytes. Raw capacity/upload failures
retain uncommitted packs. `audio_custody` events (and opt-in pusher opcode 203)
are audio receipts. On opted-in mono Listen sockets, `capture_committed.audio_custody`
can carry the matching subset of a committed manifest's frames, with the original and
manifest pins. A bare transcript range carries no audio release authority. If available,
`audio_custody.recording_session_id` names the recording bound to the pack's conversation.
`AUDIO_DURABLE_OUTBOX_ENABLED=false` is the emergency legacy rollback.
`AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED` defaults to `true`; only literal `true`
enables optional lossless FLAC for new mono PCM16 custody writes. Other values
retain PCM. Both formats retain the same decoded samples and frame positions;
media hashes pin stored plaintext, while `pcm_sha256` pins original samples.
Existing FLAC readers remain available with this writer switch off.
`AUDIO_CUSTODY_FRAMED_PERCENT` defaults to `0`, independently of archive percent.
Admitted v2 16 kHz pusher windows retain frame starts, sample counts and gap
markers across send pauses. The 60 s / 16 MiB and 4096-frame bounds still
apply. Raw/PCM discovery exposes frame spans with decoded sample offsets;
receipt-based WAL release remains per part, with both immutable generations
and plaintext digests. Readers continue walking old framed objects at percent 0.
See [custody, recovery, metrics and acceptance](../runbooks/audio-durable-outbox.md).

## 5. Private Cloud Sync (Audio Upload)

When `private_cloud_sync_enabled` is set for the user.

```mermaid
sequenceDiagram
    participant Client
    participant Backend as Backend
    participant Pusher
    participant GCS as Google Cloud Storage
    participant Firestore

    Client->>Backend: Stream audio
    Backend->>Pusher: Forward audio bytes

    loop Every 60s batch
        Pusher->>Pusher: Encode audio to Opus
        Pusher->>GCS: Upload audio chunk
        Pusher->>Firestore: Append to conversation.audio_files[]
    end

    Note over Pusher: In LOCAL_DEVELOPMENT mode,<br/>GCS upload fails (no prod creds).<br/>Conversation lifecycle still works.
```

### Conversation playback artifact

At conversation completion (`process_conversation`, and `_finalize_sync_audio_files` for offline sync), an `audio-merge` Cloud Task (schema_version 2, name `amc-{conversation_id}-{fingerprint}`) builds **one dense per-conversation MP3** — `playback/{uid}/{conversation_id}/conversation.mp3` — containing only captured audio: intra-part gaps (&lt;90s) stay silence-filled, inter-part gaps (&gt;90s) are collapsed. The handler stamps the conversation doc with `conversation_audio`: a spans manifest (`{file_id, wall_offset, artifact_offset, len}` per part, wall offsets relative to `started_at` — the `TranscriptSegment.start` basis), both durations (`duration` = wall clock, `captured_duration` = audio only), and the `audio_files_fingerprint` it was built from.

Staleness is fingerprint-driven: when late chunks change `audio_files` (pusher batch flush after completion, offline sync, conversation merge), the stamped fingerprint no longer matches and both the call sites and the `/v1/sync/audio/{id}/urls` poll re-enqueue a rebuild under a new task name (defeating the named-task tombstone). `/urls` returns the artifact as a top-level `conversation_audio` object alongside the per-part `audio_files` list, which remains for older app versions.

### Legacy transcript decoder recovery

An explicit null or absent stored transcript field merges as empty. Other
malformed shapes and encodings raise `TranscriptSegmentsDecodeError` and remain
unchanged. Only that decoder failure earns the legacy persist loop's escape:
five consecutive pre-commit failures on the same conversation, with probes at
most once per 60 seconds. Unrelated validation, replay-receipt, and absorption
errors reset that streak. Diagnostics use the fixed `reason=` allowlist.

After a successful escape, the displaced generation enters the existing
`process_conversation` / finalization handoff in a tracked background task.
This runs for single-channel and multi-channel sessions, survives socket
teardown, and lets buffered speech persist on the new generation immediately.
Normal finalization and episode processing retain their existing policies;
this does not repair a corrupt stored transcript or force an episode boundary.
A failed or unchanged-owner rollover retains the entire pending speech batch.

The segment transaction's commit is also the legacy speech retry boundary.
Later photo or reply failures retain photos for retry without replaying already
committed speech into a fresh conversation.

### Forward canonical audio archive (default off)

`AUDIO_CANONICAL_PACKING_ENABLED=true` plus `BUCKET_CANONICAL_AUDIO` routes new
mobile as-captured Opus to a separate regional canonical archive. Pusher also
archives its supplied PCM16 capture bytes there after committing playback. Both
intakes retain their existing primary writes first; optional canonical errors
are logged and metered without failing those writes. Mobile keeps writing its
`raw-mobile-batch/` object during rollout. Successful bucket policy reads are
cached for five minutes per client and bucket. No existing objects are packed. Owner/day tar shards carry stored-byte
SHA-256, source generations, formats, provenance and conversation ranges. Source
erasure requires hash verification and embedded-manifest round-trip; durable
owner intents resume partial cleanup. Account wipe sweeps sources, packs and
indexes even when the flag is off. Linked conversation audio deletion rewrites
only affected packs. Bucket provisioning, exact lifecycle rules, pricing and
rollback are in `deploy/storage-lifecycle/FORWARD.md`; this code does not apply
bucket policies or deploy a scheduler.

Canonical conversation erasure has a durable owner-scoped deletion marker.
Intake checks it before and after source/receipt publication, cleans racing
uploads, and packing rejects marked captures. Manual merges preserve canonical
bytes, retarget packed and unpacked conversation ranges to the survivor, and
publish transitive source→survivor links for late retries. Manifest rewrites are
durable and verified; later survivor deletion re-lists sources, indexes and packs
before releasing the owner gate. Only the explicit privacy endpoint and account
wipe erase canonical audio. Shared cache/merge cleanup never implies privacy erasure.
PCM ranges include sample counts, full tail duration and plaintext byte ranges;
enhanced encryption envelopes use a **big-endian** uint32 length prefix.

### As-captured archive

Per David's 2026-10-22 ruling (P71), the as-captured archive is a fleet
default, not a trial: `AUDIO_ARCHIVE_LIVE_ENABLED` and
`AUDIO_ARCHIVE_READ_ENABLED` default **on** (flag-only kill switches, no
percent cohort) so the original live Opus packets are captured before they are
transformed for STT/pusher, using the same `omi-wal-uint32le-opus-v1` container
and shared canonical writer as the mobile Standard archive. Live packs are
owner/conversation/hour/channel bounded at 16 MiB; non-Opus PCM uses lossless
FLAC. Phone batch uploads archive their original files before decode and
acceptance; other v1/v2 offline intake is not archived (its dark
`AUDIO_ARCHIVE_SYNC_ENABLED` phase was retired on 2026-12-01). Raw metadata records
unknown legacy provenance explicitly; storage consent never authorizes training.

PCM remains available in dual-write: the pusher always writes the decoded PCM16
chunk, even when committed raw covers it (the dark phase that skipped that write
was retired on 2026-11-30, superseded by the durable audio outbox and lossless
PCM compaction). READ prefers complete, checksum-verified raw spans; missing
spans, checksum failures or identity mismatches keep the PCM path. Retain READ
for raw-only history. Archive tail flushing runs after STT drain, outside its deadline.
Regional cache routing never relocates canonical capture. Account and conversation
deletion purge live and noncurrent generations across configured buckets.

The [archive runbook](../runbooks/sync-ingest-archive.md) owns flag phases, bucket
provisioning, C023 estimates, playback/byte/deletion canaries and the per-phase
≤5%/≥12h ramp.
### Repeat-work cuts (plan v3, default off)

`PLAYBACK_ON_DEMAND_ENABLED=false` preserves eager playback warming. When enabled,
chunk-list refreshes persist metadata without warming MP3s; `/v1/sync/audio/{id}/urls`,
precache on open, and audio download enqueue the existing named audio-merge tasks.
GCS listing generations/checksums plus the complete ordered chunk geometry select
stable UUIDs. Entries without immutable source evidence retain fresh IDs. The worker
verifies stamped sources before/after merge. Conversation MP3s use immutable
fingerprint paths, including the conversation origin used for seek offsets. The
conversation key also includes `CONVERSATION_BUILD_FORMAT` (bump on gap-collapse,
span-projection or export changes), with a canonical audio-file list order.
Corrupt span sidecars invalidate only the observed MP3/sidecar generations and
rebuild as a cache miss; missing legacy sidecars are published for stamp-retry
reuse. See `docs/runbooks/playback-write-amplification.md` for force regeneration. Raw
capture bytes, metadata, retention and consent rules remain unchanged. Up to 128 recent prior IDs per group resolve to the current source identity (never
to an old artifact); stored objects remain untouched. Clients refresh `/urls` after
a longer revision history or a group split. Newly rebuilt groups receive stable IDs.
Demand tasks carry their source-identity protocol through rollback and use separate hourly task names so eager-task tombstones cannot swallow
first play; run locks coalesce cross-hour deliveries. The first request may return
pending. Measure `omi_playback_demand_to_ready_seconds` (queue/retry included),
`omi_playback_build_seconds`, and `omi_playback_artifacts_total` before widening.
Before acknowledging a pre-enable eager task, write an opaque playback recovery
epoch to the existing conversation, without reading or recreating it. A failed
write returns 503. On rollback, open/play readers reuse their loaded conversation
to select a fresh, deduped eager task name, escaping the old task's tombstone.
This adds one metadata write per deferred delivery, without a recurring queue
wake or a new Firestore read. Track `omi_playback_artifacts_total{outcome="deferred"}`.
Flag-off readers also reuse a matching immutable demand artifact and its spans.

`REPEAT_WORK_REVISION_ENABLED=false` preserves Train 1 controls. Enabled uses the
same #21679 `sync_reprocess_outbox`, leases, repair sweep and explicit Process Now
bypass. Quiet-window extension is capped at 60 minutes from the first pending mark;
new revisions during execution remain owed with their original first-pending clock.
The step-1 demand scheduler owns surface
promotion and the 1/5/60-minute tiers; this flag introduces no second queue or surface
inference. Notes (including task generation) and L1 reuse only exact effective inputs
with successful durable checkpoints, using the already loaded conversation snapshot
for cache checks. Fingerprints include source revision, rendered transcript/context,
language, owner evidence, prompt/schema implementation, resolved route and
`REPEAT_WORK_LLM_VERSION` (default `2026-10-16-v1`). Bump that version in the same
config train as a remote gateway model/prompt change. A failed output never stamps.
Task identity and export preservation remain owned by `action_item_refresh.py`.

`MEMORY_MODEL_CALL_REUSE_ENABLED` defaults on. L1 may match the same successful
checkpoint from before display translations arrived. It compares every other input,
including the rendered prompt, segment identities, timing, owner evidence and rejected
examples. The profile writer can omit a merge with an identical unedited predecessor.
Observation intake can reuse a fully validated half of a failed batch during its
existing split retry. Set the switch to false to restore those calls. The switch changes
no stored keys, publication deadlines or service tiers. Track
`omi_memory_model_calls_skipped_total{lane,reason}` alongside gateway usage.

`omi_repeat_work_features_total` counts invoked/reused/durable feature outcomes;
`omi_repeat_work_llm_calls_total` counts observed LangChain completions/errors within
the conversation processing scope. Content-free `event=repeat_work` logs join these
to durable finalizations by hashed owner/conversation key and source revision; IDs
never become metric labels. Group by the final surviving key, not finalization-event
count. This covers observed logical calls, not hidden provider transport retries or
external Jev calls; reconcile the attempt ledger/invoices before booking dollars.

SCA-4464 retired cohort-based pacing on GET `/v2/sync-local-files/{job_id}`.
The route keeps the legacy response, including the independent five-minute
poll hint for custody holds.

Rollback each new flag independently. Existing durable enrichment obligations drain
with their original queue/audience after rollback. Do not change Train 1 production
switches as part of the rollback.

### Live audio projection

`PUSHER_AUDIO_FILE_INCREMENTAL_ENABLED` defaults to `1`; `0` restores the pusher's
per-flush full prefix rebuild. Enabled sockets use exact uploaded-object metadata
between full rebuilds (first flush, 300-second refresh boundary, uncertainty,
record close and disconnect). Archive READ recomputes raw coverage overlays
through the unchanged pack index each flush, including raw-only uploads. Every
successful flush still persists fresh `audio_files` and triggers speaker retries;
custody receipts and replay reconciliation are independent and unchanged.
[Design and validation](changes/2026-11-02-pusher-audio-projection.md).

`BATCH_PIPELINE_RECOVERY_OWNER_ONLY_ENABLED` defaults to `true`: successful
quarantine-recovery requests drain only their owner's fenced merge and projection
chain and schedule targeted follow-ups. `false` restores full reconciliation in
the request. Global maintenance and discovery retain the independent serving
supervisor (20-second wait after each pass, 60-second maintenance lease TTL).
Pending jobs and result receipts remain the durable retry owner across process
loss. [Details and verification](changes/2026-11-03-recovery-owner-only.md).

### Projection sweep controls

The dedicated projection pump (`backend-projection-pump`,
`BATCH_PIPELINE_PROJECTION_PUMP_ENABLED`) was retired on 2026-12-09; projection
discovery runs only in the serving loops on backend-integration. History:
[change and ramp](changes/2026-11-05-projection-pump.md).

`BATCH_PIPELINE_SERVING_PROJECTION_SWEEP` defaults on; only `off` (after
trimming and lowercasing) skips the serving reconcile sweep. Owner wakes, held
drains, metrics refresh, maintenance and recovery dispatch keep their existing
behavior. `BATCH_PIPELINE_MAX_OWNER_DRAINS` sets the process's
owner drain capacity at import (default 8, clamped 1-16; malformed uses 8).



### Durable playback projection rebuild debt

`PUSHER_PROJECTION_DEBT_DURABLE_ENABLED` defaults **on**; `0`, `false`, or `off`
disables listen original-commit handoff, pusher handoff and repair consumption. Pusher receives the flag through
its existing `runtimeConfigMapName` `envFrom` binding; no literal env entry
shadows that ConfigMap key. The repair CronJob declares it independently through
`recordSealRepair.projectionDebtDurableEnabled` (default `true`). Rollback sets
the consumer option `false` first, then the Pusher runtime ConfigMap flag off.
Re-enabling resumes retained markers. Consumption also requires the existing
repair CronJob to be enabled, unsuspended and runtime-enabled; this contract
does not activate it.

Exhausted close retries, empty close discovery, socket cleanup, and terminal
transient/InvalidArgument batch failures hand off one
`record_projection_rebuild_due` marker per user/conversation into
`record_projection_rebuild_jobs/{sha256(JSON([uid,cid]))}`. Fields are `kind`,
`owner_id`, `conversation_id`, and UTC `requested_at`; no content or conversation
status is stored. Successful handoffs coalesce. Terminal handoffs enqueue into
one metadata-only background task and never await Firestore or change recording
completion. A separate bounded retry inventory holds up to 128 overflow owners;
cleanup can add the 128 cached owners (256 total). Each task attempts at most two
batch writes with a one-second SDK timeout and 1.25-second async attempt budget.
Cleanup shares one three-second total budget across every marker and retry;
marker failure never gates socket close or recording completion. Failure emits
`marker_write_failed`; inventory saturation emits `marker_retry_overflow`, with
sanitized logs and `omi_pusher_projection_debt_total` outcomes. Persistent storage
failure, saturation, or process death before commit can still prevent handoff;
the marker is not a WAL.

Playback repair scans up to 128 markers per pass in request-time and document-ID
order. The consumer checkpoints its position in a fixed request-time cohort and
wraps to the oldest outstanding requests after reaching its end. Refusals,
errors and interruptions leave the marker's request time intact. Preview
neither rebuilds nor writes. The separate terminal sweeper, when enabled, walks
a fixed creation-time cohort by document ID and starts a new cohort one day
after completing its current one.

Confirmed empty inventory and strict raw-validation refusals can retire
after seven days from Firestore document creation, including across coalesced
requests. Their dispositions are `retired_no_objects` and `retired_raw_invalid`.
Retirement rereads the marker version and the conversation's
`record_upload_sessions` in the same transaction as marker deletion. It requires
an empty producer map or an inactive legacy row with no map and no projected
audio. A producer mint or marker replacement before commit conflicts with
deletion. Privacy-held and incomplete-discovery debt remains due. A confirmed
empty inventory also checks for retained object generations before retirement.

The aggregate report and Prometheus gauges expose marker count (saturated at
10,001), oldest request age and capacity state. `capacity_exceeded` is alertable.
`omi_projection_rebuild_pressure_blocked` and the aggregate
`pressure_fenced_count`/`pressure_blocked` report when producer fences block
retirement under pressure. Full rebuild refuses a tombstone or absent
conversation before discovery, then transactionally rechecks privacy/deletion
and the prior `audio_files` revision. Only `audio_files` may change.
Temporary privacy/generation holds and active producer fences retain debt.
Younger strict raw-validation refusals, such as overlapping capture frames,
are counted as `raw_invalid` and kept for a later pass.
Successful final rebuild or permanent owner revocation clears only the observed
marker version; a replacement marker always wins. No PCM or audio-object
mutation occurs. The [phase 5C change note](./changes/2026-11-06-durable-projection-debt.md)
records scope and verification limits.

Since 2026-11-16, a consented mono listen original pack also awaits a coalesced
marker write after its immutable media and manifest commit, before releasing its
retained pack or sending a phone custody receipt. Failure retries that exact
pack; no successful relay send grants storage coverage. Cold rebuild preflights
privacy before audio reads, refreshes the raw inventory, and validates only
uncovered originals through their manifest and decoded frame union. It pins
media generation/metadata and checks hashes, sample counts, owner and positions;
real gaps and zero-sample entries never become silence or coverage. Each
rebuild has a 20-second proof deadline, 4,096 inventory entries, at most 64 new
pack decodes and 128 MiB decoded input, with each stored pack at most 16 MiB.
The five-minute proof cache holds at most 1,024 media proofs / 4,096 spans and
no PCM; current media metadata and manifest must still validate on every hit.
Bound exhaustion, timeout, deletion, cancellation or ambiguity retains debt.
The existing transaction still rechecks privacy and the prior audio_files
revision. Recovery neither dispatches STT nor clears producer fences.
Archive-required batch intake refreshes the original inventory instead of
using the 120-second cross-pod cache. Ordinary playback selection is unchanged.

`omi_audio_relay_samples_total{stage="sent|committed|recovered|missing"}` counts
observations including retries: transport sends, listen original commits,
validated uncovered candidates after a successful recovery transaction, and candidates whose proof failed, respectively.
These are native-rate samples at send/commit and 16 kHz samples at recovery;
do not subtract stages as a loss rate or interpret `missing` as permanent loss.
No stage is a phone receipt. `omi_audio_raw_pack_exclusions_total{reason}` exposes
closed inventory exclusion reasons. See the
[relay recovery note](./changes/2026-11-16-pusher-gap-recovery.md)
for rollout and local verification.

## Shadow custody comparison

Listen samples private-cloud owners only when `LISTEN_PUSHD_ROUTE_MODE=shadow`
and `LISTEN_PUSHD_MIRROR_PERCENT` is in (0, 100] (default 0). The primary stays
on Python. Each successful primary connection gets a fresh random 128-bit
`mirror_id` on `HOSTED_PUSHD_API_URL/v1/trigger/mirror`. Pushd registers this
path only in shadow mode. It requires private-cloud settings (use live settings
for the sample). Keep the existing internal shared-secret boundary. Never log
headers. `X-Mirror-Owner` supplies the settings lookup and `X-Mirror-Key` is
an ephemeral random 32-byte hex HMAC key.

Listen queues at most 64 frames and 4 MiB per socket after primary sends.
It forwards binary 100, 101, 103 and 104 unchanged, omits 102 and 105, and
abandons samples on credential-bearing controls, overflow or transport failure.
Pushd runs the session and F4 seals without sink workers or writes. Both sides
hash the ordered concatenation of HMAC-SHA256(key, UTF-8 cid or empty),
first sequence and sample count (two big-endian uint64s), raw PCM SHA-256
and the first frame's gap flag (one byte). The chain resets on reconnect.

Run `python scripts/join_custody_mirrors.py listen.txt pushd.jsonl` from backend
on one matched interval of mirror events (listen text messages and pushd JSON).
Include drops for investigation. Invalid, duplicate, incomplete or unequal
evidence fails closed. Equal empty pairs are reported separately. Require 500 matched nonempty sockets, 50 with
opcode 103 and 13 successful reconnects. A match compares accepted windows
only. It says nothing about persistence or playback.
