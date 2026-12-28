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

`BATCH_COLDLINE_DECODE_REUSE_ENABLED` reuses verified lengths and hashes after fresh versioned listing in a 4 MiB per-process memo without
audio; overlaps and seal tail prechecks still decode. `PRIVATE_SYNC_ADMISSION_REUSE_ENABLED` checks a unique manifest by version instead of
listing per fragment. Framed and receipt reads reuse encoded bodies after metadata reload. Coldline fragments over 30 days old reuse
verified length and digest only with matching media and manifest versions. `BATCH_COLDLINE_FRAGMENT_REUSE_ENABLED` also allows 4 MiB of
pinned object bytes per walk for repeated fragments, each still compared for actual overlaps. Disabling either Coldline switch restores
independent fragment downloads; `BATCH_SOURCE_VERIFIED_METADATA_REUSE_ENABLED=false` also restores metadata reloads. WAL release requires
separate byte comparison. See the [rollout and readback runbook](../runbooks/private-sync-inventory-manifest-reuse.md).

Four default-on Wave 1 controls cover playback LIST reuse, derived-bucket
discovery, private-sync metadata, and staging recovery metadata. Each
switch restores its preceding read path when set to false. See the
[Wave 1 runtime switches](../runbooks/private-sync-inventory-manifest-reuse.md#sca-4225-wave-1).

## Pusher receive work and committed projection capacity

Pusher counts received frames as `pusher_socket_frames_total` with closed `kind` (`heartbeat`, `audio`, `control`, `invalid`) and
`age_bucket` (`<5m`, `5m_to_30m`, `30m_plus`) labels. Receive work is measured separately for `record_begin`, `custody_commit`,
`projection_enqueue`, `inline_finish` and `drain`. A wait crossing 300 seconds increments `pusher_receive_work_stalls_total` once and stays
in `pusher_receive_work_stalled_handlers` until completion or cancellation. `pusher_receive_work_duration_seconds` records completed waits.

`pusher_socket_closed_total` runs in a synchronous finalizer with closed reason, age and `frames_seen` (`none`, `control_only`, `audio`)
labels; it counts handler exit after cleanup, not proof that TCP stayed open. `omi_pusher_record_close_abandoned_outstanding` counts
abandoned metadata calls until their futures settle; `omi_pusher_record_close_outstanding_refusals_total` counts admissions refused at the
outstanding-call cap. Twelve never-settling calls can stop further close progress in that process while the producer fences remain:
accepted, observable behavior, not a trigger for age-based release. All seven families use the authenticated `/metrics` router and
`pusher-metrics` scrape configuration; release verification must prove the targets are up and queryable.

After immutable custody commits, the receipt enters one owned pending projection slot before ACK or queue waiting. The slot holds a
reference, never PCM. The receiver discards its committed window buffer before it waits; only the queue capacity wait uses the 300-second
receive-liveness budget. Expiry stops frame admission and enters ordinary close/drain with the slot intact. Queue release transfers the
reference at the tail in capture order. Queued and slotted references both take part in per-conversation drain proof before producer tokens
can clear. Refused closed-drain admission retains the durable producer fence and receipts, as do unknown commit outcomes, which shutdown
tail cleanup never reruns. Peer departure during custody ACK is not an application failure.

`PUSHER_STORAGE_PCM_BUDGET_MB` defaults to 0 (off), in MiB. Enabled values must be at least 27 MiB so an idle live lane can admit the full
20 MiB socket window. Admission is non-blocking, process-wide and covers only queued/running custody PCM writes, with 25% headroom reserved
for shutdown tails; record metadata and projection operations stay ungated. Refusal submits nothing, issues no receipt or opcode-203 ACK,
preserves the buffered windows and frame checkpoints, and never closes the socket. The first live refusal pauses that receive task
(cancellable), probing admission every 50ms; tails use the reserved lane without waiting. Enabled windows cap at 4096 checkpoints.
Accounting faults fail open with bounded reasons. Every unresolved owner stays fenced through failure, cancellation and ACK departure (also
with the flag off); an earlier receipt never certifies a later buffered tail.
See the [byte admission runbook](../runbooks/audio-durable-outbox.md#pusher-pcm-storage-byte-admission-default-off).

`PUSHER_PROJECTION_QUEUE_WAIT_BOUND_ENABLED=false` restores unbounded capacity waiting for new sockets; ownership, measurements and ACK
classification stay active. Unset or malformed values keep the deadline on. There is no audio-idle reclaim or age-based token release.

## Durable audio outbox (default on)

Consented raw capture and pusher PCM require immutable media plus a generation-pinned frame manifest before relinquishing custody. Listen
gates transcript commits and pusher sends on its archive barrier. Pusher queues bounded durable references; overflow applies backpressure or
flushes an older projection, keeping its archived bytes. Raw capacity/upload failures retain and retry packs. `audio_custody` events (and
opt-in pusher opcode 203) are audio receipts. On opted-in mono Listen sockets, `capture_committed.audio_custody` can carry the matching
subset of a committed manifest's frames, with the original and manifest pins; `audio_custody.recording_session_id`, when available, names
the recording bound to the pack's conversation. A bare transcript range releases no audio.
`AUDIO_DURABLE_OUTBOX_ENABLED=false` is not an approved rollback. See `../runbooks/audio-durable-outbox.md`.

`AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED` defaults to `true`; only literal `true` enables lossless FLAC for new mono PCM16 custody writes, and
other values retain PCM. Both keep the same decoded samples and frame positions; media hashes pin stored plaintext, while `pcm_sha256` pins
original samples. FLAC readers stay available with the writer off. `AUDIO_CUSTODY_FRAMED_PERCENT` defaults to `0`, independently of archive
percent. Admitted v2 16 kHz pusher windows retain frame starts, sample counts and gap markers across send pauses, within the 60 s / 16 MiB
and 4096-frame bounds. Raw/PCM discovery exposes frame spans with decoded sample offsets; receipt-based WAL release remains per part, with
both immutable generations and plaintext digests. Readers continue walking old framed objects at percent 0.
See [custody, recovery and acceptance](../runbooks/audio-durable-outbox.md) and [regional rollback](changes/2026-12-23-regional-raw-live.md).
See [how merges verify duplicate phone audio](changes/2026-12-23-merge-phone-capture-copies.md). Raw audio covered
only by time [moves into the merged recording](changes/2026-12-26-merge-carries-hidden-raw.md); the copies of a merge that
stopped [are removed](changes/2026-12-26-merge-leftovers.md).

**Merging existing framed receipts at 0.** The framed percentage controls new capture windows.
Even at 0, `backend-sync` [recommits framed audio](changes/2026-12-26-merged-framed-audio.md)
under the merged ID before deleting the sources. [New merge copies use private storage](changes/2026-12-26-private-framed-merge-copies.md)
without reserving or publishing `raw_live_routes`. With regional routing enabled, retries verify
and reuse an existing regional receipt. A pending regional reservation stops the merge.
Only the exact source generations successfully recommitted are exempt from `set-aside/`.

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

### Stored playback spans

Firestore `audio_files` stays an array of file maps. For each file, `chunk_spans` can be the original list or
`z1:` followed by standard padded base64 of one zlib stream of big-endian binary64 (start, end) pairs in list order.
The number of pairs must match the unchanged `chunk_timestamps` list. Decode at most 10,000 pairs per file.
Reject unknown encodings, trailing data, non-finite or non-increasing bounds and count mismatches. The API and
playback fingerprints always use the original list of maps. Never infer times from the grouping gap or duration.

### Conversation playback artifact

Playback, backup and precache check visibility. V3 omits uncertain sources and trims deleted intervals before encoding. Signed links expire normally. Card reads verify current source claims and merge lineage. Mixed views omit unscoped derivatives. Legacy owners retain existing text on missing claims without gaining access to media.

At completion, `process_conversation` or offline `_finalize_sync_audio_files` queues an `audio-merge` Cloud Task (schema_version 2, `amc-{conversation_id}-{fingerprint}`). It builds one dense MP3 at `playback/{uid}/{conversation_id}/conversation.mp3`. Gaps within parts (&lt;90s) stay silent. Gaps between parts collapse. The handler stamps `conversation_audio` with spans (`{file_id, wall_offset, artifact_offset, len}`, wall offsets from `started_at` like `TranscriptSegment.start`), wall `duration`, audio-only `captured_duration` and `audio_files_fingerprint`.

Late chunks (Pusher flush, offline sync, merge) change `audio_files`. A fingerprint mismatch triggers a rebuild under a fresh task name at call sites and on `/v1/sync/audio/{id}/urls` polls, avoiding the old task tombstone. Polls return top-level `conversation_audio` alongside `audio_files` for older clients.

A deletion gate only delays a sync chunk: its store retries for up to 24 h, rechecking deletion each time.

### Legacy transcript decoder recovery

An explicit null or absent stored transcript field merges as empty. Other malformed shapes and encodings raise
`TranscriptSegmentsDecodeError` and remain unchanged. Only that failure earns the legacy persist loop's escape: five consecutive pre-commit
failures on the same conversation, with probes at most once per 60 seconds. Validation, replay-receipt, and absorption errors reset the
streak. Diagnostics use the fixed `reason=` allowlist.

After a successful escape, the displaced generation enters the `process_conversation` / finalization handoff in a tracked background task
that survives socket teardown, and buffered speech persists on the new generation immediately. It does not repair a corrupt stored
transcript or force an episode boundary. A failed or unchanged-owner rollover retains the entire pending speech batch.

The segment transaction's commit is also the legacy speech retry boundary: later photo or reply failures retain photos for retry without
replaying committed speech into a fresh conversation.

### Forward canonical audio archive (default off)

`AUDIO_CANONICAL_PACKING_ENABLED=true` plus `BUCKET_CANONICAL_AUDIO` routes new mobile as-captured Opus to a separate regional canonical
archive. Pusher also archives its supplied PCM16 capture bytes there after committing playback. Both intakes keep their primary writes first
(mobile keeps its `raw-mobile-batch/` object); canonical errors are logged and metered without failing those writes. Owner/day tar shards
carry stored-byte SHA-256, source generations, formats, provenance and conversation ranges. Source erasure requires hash verification and
embedded-manifest round-trip; durable owner intents resume partial cleanup. Account wipe sweeps sources, packs and indexes even when the
flag is off. Linked conversation audio deletion rewrites only affected packs. Bucket provisioning, lifecycle rules, pricing and rollback are
in `deploy/storage-lifecycle/FORWARD.md`.

Canonical conversation erasure has a durable owner-scoped deletion marker. Intake checks it before and after source/receipt publication and
cleans racing uploads; packing rejects marked captures. Manual merges preserve canonical bytes, retarget conversation ranges to the
survivor, and publish transitive source→survivor links for late retries. Manifest rewrites are durable and verified; later survivor deletion
re-lists sources, indexes and packs before releasing the owner gate. Only the explicit privacy endpoint and account wipe erase canonical
audio; shared cache/merge cleanup never implies privacy erasure. PCM ranges include sample counts, full tail duration and plaintext byte
ranges;
enhanced encryption envelopes use a **big-endian** uint32 length prefix.

### As-captured archive

`AUDIO_ARCHIVE_LIVE_ENABLED` and `AUDIO_ARCHIVE_READ_ENABLED` default **on** for the whole fleet (David's 2026-10-22 ruling, P71; kill
switches, no percent cohort). Original live Opus packets are captured before they are transformed for STT/pusher, using the same
`omi-wal-uint32le-opus-v1` container and canonical writer as the mobile Standard archive. Live packs are owner/conversation/hour/channel
bounded at 16 MiB; non-Opus PCM uses lossless FLAC. Phone batch uploads archive their original files before decode and acceptance; other
v1/v2 offline intake is not archived (`AUDIO_ARCHIVE_SYNC_ENABLED` is retired). Raw metadata records unknown legacy provenance explicitly;
storage consent never authorizes training.

The pusher always writes the decoded PCM16 chunk too, even when committed raw covers it. READ prefers complete, checksum-verified raw spans;
missing spans, checksum failures or identity mismatches keep the PCM path. Retain READ for raw-only history. Archive tail flushing runs
after STT drain, outside its deadline. Regional cache routing never relocates canonical capture. Account and conversation deletion purge
live and noncurrent generations across configured buckets.

The [archive runbook](../runbooks/sync-ingest-archive.md) owns flag phases, bucket provisioning, C023 estimates, playback/byte/deletion
canaries and the per-phase ≤5%/≥12h ramp.
### Repeat-work cuts (plan v3, default off)

`PLAYBACK_ON_DEMAND_ENABLED=false` preserves eager playback warming. When enabled, chunk-list refreshes persist metadata without warming
MP3s; `/v1/sync/audio/{id}/urls`, precache on open, and audio download enqueue the named audio-merge tasks. GCS listing
generations/checksums plus the complete ordered chunk geometry select stable UUIDs; entries without immutable source evidence retain fresh
IDs. The worker verifies stamped sources before/after merge. Conversation MP3s use immutable fingerprint paths that include the seek-offset
origin, a canonical audio-file list order and `CONVERSATION_BUILD_FORMAT` (bump on gap-collapse, span-projection or export changes). Corrupt
span sidecars invalidate only the observed MP3/sidecar generations and rebuild as a cache miss. See
`docs/runbooks/playback-write-amplification.md` for force regeneration. Raw capture bytes, metadata, retention and consent rules remain
unchanged. Up to 128 recent prior IDs per group resolve to the current source identity (never to an old artifact). Demand tasks carry their
source-identity protocol through rollback and use separate hourly task names; run locks coalesce cross-hour deliveries. The first request
may return pending. Measure `omi_playback_demand_to_ready_seconds` (queue/retry included), `omi_playback_build_seconds`, and
`omi_playback_artifacts_total` before widening.

Before acknowledging a pre-enable eager task, write an opaque playback recovery epoch to the existing conversation, without reading or
recreating it; a failed write returns 503. On rollback, open/play readers use it to select a fresh, deduped eager task name, escaping the
old task's tombstone. Track `omi_playback_artifacts_total{outcome="deferred"}`. Flag-off readers also reuse a matching immutable demand
artifact and its spans.

`REPEAT_WORK_REVISION_ENABLED=false` preserves Train 1 controls. Enabled uses the same `sync_reprocess_outbox`, leases, repair sweep and
explicit Process Now bypass. Quiet-window extension is capped at 60 minutes from the first pending mark; revisions during execution remain
owed with their original first-pending clock. The step-1 demand scheduler owns surface promotion and the 1/5/60-minute tiers. Notes
(including task generation) and L1 reuse only exact effective inputs with successful durable checkpoints. Fingerprints include source
revision, rendered transcript/context, language, owner evidence, prompt/schema implementation, resolved route and `REPEAT_WORK_LLM_VERSION`
(default `2026-10-16-v1`); bump that version in the same config train as a remote gateway model/prompt change. A failed output never stamps.
`action_item_refresh.py` owns task identity and export preservation.

`omi_repeat_work_features_total` counts invoked/reused/durable feature outcomes; `omi_repeat_work_llm_calls_total` counts observed LangChain
completions/errors, not hidden provider retries or external Jev calls. Content-free `event=repeat_work` logs join these to durable
finalizations by hashed owner/conversation key; IDs never become metric labels.

GET `/v2/sync-local-files/{job_id}` keeps the legacy response, including the five-minute poll hint for custody holds. Roll back each flag
independently; existing durable enrichment obligations drain with their original queue/audience.

### Live audio projection

`PUSHER_AUDIO_FILE_INCREMENTAL_ENABLED` defaults to `1`; `0` restores the per-flush full prefix rebuild. Enabled sockets use exact
uploaded-object metadata between full rebuilds (first flush, 300-second refresh boundary, uncertainty, record close and disconnect). Archive
READ recomputes raw coverage overlays through the pack index each flush, including raw-only uploads. Every successful flush still persists
fresh `audio_files` and triggers speaker retries; custody receipts and replay reconciliation are independent. [Design and
validation](changes/2026-11-02-pusher-audio-projection.md).

`BATCH_PIPELINE_RECOVERY_OWNER_ONLY_ENABLED` defaults to `true`: successful quarantine-recovery requests drain only their owner's fenced
merge and projection chain and schedule targeted follow-ups; `false` restores full reconciliation in the request. Pending jobs and result
receipts remain the durable retry owner across process loss. [Details and verification](changes/2026-11-03-recovery-owner-only.md).

### Projection sweep controls

Projection discovery runs only in the serving loops on backend-integration; the dedicated pump (`backend-projection-pump`,
`BATCH_PIPELINE_PROJECTION_PUMP_ENABLED`) is [retired](changes/2026-11-05-projection-pump.md).

`BATCH_PIPELINE_SERVING_PROJECTION_SWEEP` defaults on; only `off` (trimmed, lowercased) skips the serving reconcile sweep, never owner
wakes, held drains, metrics refresh, maintenance or recovery dispatch. `BATCH_PIPELINE_MAX_OWNER_DRAINS` sets owner drain capacity at import
(default 8, clamped 1-16; malformed uses 8).

### Durable playback projection rebuild debt

`PUSHER_PROJECTION_DEBT_DURABLE_ENABLED` defaults **on**; `0`, `false`, or `off` disables listen original-commit handoff, pusher handoff and
repair consumption. Pusher receives the flag through its `runtimeConfigMapName` `envFrom` binding; no literal env entry shadows that key.
The repair CronJob declares it independently through `recordSealRepair.projectionDebtDurableEnabled` (default `true`) and must itself be
enabled, unsuspended and runtime-enabled. Rollback sets the consumer option `false` first, then the Pusher runtime ConfigMap flag off.
Re-enabling resumes retained markers.

Python Listen remembers a positive, matching storage receipt until a marker write that started
after that receipt succeeds. If the writer drains first, its settlement transaction can refresh
the same marker while removing its own token. This requires explicit cloud sync on both records,
current privacy and deletion checks, and a live writer token. A consumer can retire only the
marker version it observed. The retry grants no phone receipt and cannot survive a process exit.

Exhausted close retries, empty close discovery, socket cleanup, and terminal transient/InvalidArgument batch failures hand off one
`record_projection_rebuild_due` marker per user/conversation into `record_projection_rebuild_jobs/{sha256(JSON([uid,cid]))}`. Fields are
`kind`, `owner_id`, `conversation_id`, and UTC `requested_at`; no content or conversation status is stored. Handoffs coalesce and run in one
metadata-only background task that never awaits Firestore or changes recording completion. A bounded retry inventory holds up to 128
overflow owners; cleanup can add the 128 cached owners (256 total). Each task attempts at most two batch writes with a one-second SDK
timeout and 1.25-second async attempt budget; cleanup shares one three-second total budget. Marker failure emits `marker_write_failed`
(`marker_retry_overflow` on saturation), with sanitized logs and `omi_pusher_projection_debt_total` outcomes. Persistent storage failure,
saturation, or process death before commit can still prevent handoff; the marker is not a WAL.

Playback repair scans up to 128 markers per pass in request-time and document-ID order, checkpoints its position in a fixed request-time
cohort and wraps to the oldest outstanding requests at its end. Refusals, errors and interruptions leave the request time intact. Preview
neither rebuilds nor writes. The separate terminal sweeper, when enabled, walks a fixed creation-time cohort by document ID and starts a new
cohort one day after completing its current one.

Confirmed empty inventory and strict raw-validation refusals can retire (`retired_no_objects`, `retired_raw_invalid`) after seven days from
Firestore document creation, including across coalesced requests. Retirement rereads the marker version and the conversation's
`record_upload_sessions` in the same transaction as marker deletion. It requires an empty producer map or an inactive legacy row with no map
and no projected audio; a producer mint or marker replacement before commit conflicts with deletion. Privacy-held and incomplete-discovery
debt remains due. A confirmed empty inventory also checks for retained object generations before retirement.

The aggregate report and Prometheus gauges expose marker count (saturated at 10,001), oldest request age and capacity state;
`capacity_exceeded` is alertable. `omi_projection_rebuild_pressure_blocked` and the aggregate `pressure_fenced_count`/`pressure_blocked`
report when producer fences block retirement. Full rebuild refuses a tombstone or absent conversation before discovery, then transactionally
rechecks privacy/deletion and the prior `audio_files` revision. Only `audio_files` may change; no PCM or audio object is mutated.
Privacy/generation holds, active producer fences and younger strict raw-validation refusals (`raw_invalid`) retain debt. Successful final
rebuild or permanent owner revocation clears only the observed marker version. Scope: [phase 5C change
note](./changes/2026-11-06-durable-projection-debt.md).

A consented mono listen original pack also awaits a coalesced marker write after its immutable media and manifest commit, before releasing
its retained pack or sending a phone custody receipt. Failure retries that exact pack; no successful relay send grants storage coverage.
Cold rebuild preflights privacy before audio reads, refreshes the raw inventory, and validates only uncovered originals through their
manifest and decoded frame union. It pins media generation/metadata and checks hashes, sample counts, owner and positions; real gaps and
zero-sample entries never become silence or coverage. Bounds: a 20-second proof deadline, 4,096 inventory entries, at most 64 new pack
decodes and 128 MiB decoded input, each stored pack at most 16 MiB, and a five-minute proof cache of 1,024 media proofs / 4,096 spans with
no PCM. Bound exhaustion, timeout, deletion, cancellation or ambiguity retains debt. Recovery neither dispatches STT nor clears producer
fences.

`omi_audio_relay_samples_total{stage="sent|committed|recovered|missing"}` counts observations including retries: transport sends, listen
original commits, validated uncovered candidates after a successful recovery transaction, and candidates whose proof failed, respectively.
Do not subtract stages as a loss rate or interpret `missing` as permanent loss; no stage is a phone receipt.
`omi_audio_raw_pack_exclusions_total{reason}` exposes closed inventory exclusion reasons. See the [relay recovery
note](./changes/2026-11-16-pusher-gap-recovery.md) for rollout and local verification.

## Shadow custody comparison

Listen samples private-cloud owners only when `LISTEN_PUSHD_ROUTE_MODE=shadow` and `LISTEN_PUSHD_MIRROR_PERCENT` is in (0, 100] (default 0).
The primary stays on Python. Each successful primary connection gets a fresh random 128-bit `mirror_id` on
`HOSTED_PUSHD_API_URL/v1/trigger/mirror`, which Pushd registers only in shadow mode. It requires private-cloud settings and the existing
internal shared-secret boundary. Never log headers. `X-Mirror-Owner` supplies the settings lookup; `X-Mirror-Key` is an ephemeral random
32-byte hex HMAC key.

Listen queues at most 64 frames and 4 MiB per socket after primary sends. It forwards binary 100, 101, 103 and 104 unchanged, omits 102 and
105, and abandons samples on credential-bearing controls, overflow or transport failure. Pushd runs the session and F4 seals without sink
workers or writes. Both sides hash the ordered concatenation of HMAC-SHA256(key, UTF-8 cid or empty), first sequence and sample count (two
big-endian uint64s), raw PCM SHA-256 and the first frame's gap flag (one byte). The chain resets on reconnect.

Run `python scripts/join_custody_mirrors.py listen.txt pushd.jsonl` from backend on one matched interval of mirror events (listen text
messages and pushd JSON). Invalid, duplicate, incomplete or unequal evidence fails closed; equal empty pairs are reported separately.
Require 500 matched nonempty sockets, 50 with opcode 103 and 13 successful reconnects. A match compares accepted windows only and says
nothing about persistence or playback.

### Playback saver claims

`GO_BATCH_AUDIO_SAVER_PARALLEL` (chart `audioSaver.parallel`, 1–8, default 1) limits active saves per pod.
The pod leases eight sessions for 15 minutes, starts none after ten minutes or SIGTERM, and drains active saves.
Sessions of one owner run serially within a pod. Across pods the existing create-only writes, generation checks,
privacy fences and transactional publication still apply. No name, policy or deletion decision is shared across writes.

`GO_BATCH_AUDIO_SAVER_STOP_SAVES` caps new files; `GO_BATCH_AUDIO_SAVER_CHECK_SHARE` samples read-backs. A failed
check leaves the piece owed and off the playback list. See the [first run](../runbooks/batch-runtime-ramp.md#standalone-saver-deployment).

The signed empty-owner POST to `/internal/batch/session-audio-claim` accepts either `{"limit":8}` for leases
or `{"reserve":true}` for one fleet credit. A version 1 reply with positive `grant_seconds` grants one
milli-dollar until that many seconds after request start on the monotonic clock. Zero, an invalid response
or an unavailable route grants nothing. See the [daily stop](../runbooks/batch-runtime-ramp.md#pull-playback-saves-on-spare-batch-cpu).

Claim the earliest outstanding staged generation per due session, falling back to receipt time for legacy
generations. Prioritize copies due before January 7, 2027 UTC or within three days, whichever horizon is later.
When the horizon reaches January 11 at 18:00 UTC, use seven days of retention instead of fourteen. Outside
that window three of four slots favor recent publications and the rest favor long-owed work.
