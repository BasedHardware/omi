# Private-sync inventory manifest body reuse

The Nov 15 Pusher rollout admitted gapped, unframed raw-live packs into the
playback inventory. Their frame offsets come from the writer's custody
manifest. A raw-pack commit invalidates the conversation's inventory, so the
next listing can read the same existing manifest bodies again before encoded
coverage removes entries from the playback projection.

### SCA-6215 listed reads

The [runtime contract](../listen_pusher_pipeline/audio-custody-and-playback.md#pusher-playback-inventory-manifest-reuse)
covers two independent rollback controls. Set
`PRIVATE_SYNC_COMPACT_MANIFEST_REUSE_ENABLED=false` to disable compression
and per-pack inventory hits. Set `BATCH_COLDLINE_FRAGMENT_REUSE_ENABLED=false`
to disable within-walk fragment reuse. Check CPU, memory, custody refusals,
admission latency and `coldline_fragment` avoided payloads alongside raw GETs.

Compare the sum across old and new caller names during rollout. Admission
inventory moved from `utils.executors:_tracked` to
`utils.batch_pipeline.live:list_admission_chunks` and
`utils.batch_pipeline.record_partial:list_partial_chunks`. Retained reads
formerly grouped under `live:retained_record_units` now name the consumer,
including `live:next_admission_unit`, `record_partial_audio:missing_units`,
`record_gap_fill:retained_end`, `record_lease_append:retain` and repair
callers. A disappearing old label alone measures no savings.

The [runtime contract](../listen_pusher_pipeline/audio-custody-and-playback.md#pusher-playback-inventory-manifest-reuse)
covers the default-on controls. `PRIVATE_SYNC_LISTED_BODY_REUSE_ENABLED=false`
restores the ordinary Pusher conditional metadata GET and the original bypass
elsewhere. `PRIVATE_SYNC_INVENTORY_MANIFEST_BODY_CACHE_ENABLED=false`
disables inventory body reuse entirely. Missing or ambiguous listings never
supply a cache key. Request-local remembered keys still require live proof.
The new path skips both GETs on a warm lookup after a fresh LIST.

Set `BATCH_COLDLINE_DECODE_REUSE_ENABLED=false` to download every retained
source again. `BATCH_SOURCE_VERIFIED_METADATA_REUSE_ENABLED=false` disables
both decode reuse and source metadata reuse. Neither switch changes storage.
Compare `omi_private_sync_call_total` by caller, kind and storage class on
matched serving windows. Check `omi_gcs_read_calls_avoided_total` for
`coldline_decode`, `source_metadata` and `listed_inventory_manifest`, plus
custody exclusions, admission failures and playback coverage. These are
logical skips. Use settled billing to credit savings.

For SCA-6215, `PRIVATE_SYNC_ADMISSION_REUSE_ENABLED=false` restores the previous
receipt and framed payload reads, fragment LISTs and Coldline decode path.
Compare `pinned_manifest`, `admission_manifest` and `coldline_decode` avoided
calls with actual GET/LIST rates. Count the live manifest metadata checks
that replace per-fragment LISTs. Discovery still lists current objects and
must reject missing or ambiguous manifests. A fresh process starts cold.

Production sets `PUSHER_INVENTORY_MANIFEST_LONG_TTL_ENABLED=true` on Pusher,
Listen and the four Cloud Run services. This extends the lifetime from 120 to 900
seconds under the same process-local 8 MiB budget. Set it to `false` for the
120-second control. Entries expire from insertion and enter the cache only
after media binding and gap-count validation. The lifetime applies to encoded bodies only.

Compare native private-sync `ReadObject` requests and `network_sent_bytes_count`
for the `ReadObject` method over matching workload windows. Use the
`playback_inventory` payload counter from PR #25779 to isolate the change once
it is serving. The counter covers shared inventory helpers. Each cache hit avoids one payload GET and its response bytes. Compare billed SKU `3C8A-99C5-F47B` across complete UTC days.

For the TTL comparison, match full UTC days, serving code and workload between
flag settings. Measure `omi_pusher_inventory_manifest_cache_events_total`
by `event` for hits, misses and byte-budget evictions, alongside Pusher memory,
CPU, list traffic, playback coverage and custody exclusions. The
`pusher_inventory_manifest` change label on the GCS read reuse counters gives
skipped payload GETs, encoded body bytes and replacement operations. Use native
GCS response-byte metrics for the wire comparison and report the difference
from billed bytes. At D+2, record settled private-sync North America transfer
GiB/day and dollars/day plus bucket ReadObject/day. Debit replacement and
fallback operations and any added compute. Count savings once with SCA-4225
and exclude the effect of the main roll.

## SCA-4225 operation-local reads

The controls below default on. Set the affected variable to `false` and
verify the previous request path on the serving revision.

| Runtime switch | Counter change label | Scope |
|---|---|---|
| `PRIVATE_SYNC_KNOWN_KEY_LIST_REUSE_ENABLED` | `known_key` | Verify the unique custody-manifest key from this operation's inventory before skipping a duplicate per-pack LIST. A stale key returns to discovery. |
| `PRIVATE_SYNC_REQUEST_READ_MEMO_ENABLED` | `manifest_memo`, `pack_memo`, `batch_pack_memo` | Keep up to 16 MiB of verified read data per memo. Preserve the live metadata, checksum, sample coverage and playback publication checks. |
| `BATCH_SOURCE_VERIFIED_METADATA_REUSE_ENABLED` | `source_metadata` | Reuse versioned source metadata from fresh raw inventory or an authenticated retained manifest. Legacy manifests load metadata normally. Only the digest-checked materializer retries a stale metadata precondition. |
| `BATCH_ARTIFACT_METADATA_REUSE_ENABLED` | `staging_metadata` | Reuse the already loaded generation and size proof for recovery result readback, with authorization and bounded decryption. |

Compare `omi_gcs_read_calls_avoided_total` with
`omi_gcs_read_replacement_calls_total` by change and method.
`omi_gcs_read_payload_bytes_avoided_total` counts observed object body bytes.
Use native GCS sent-byte series for LIST and metadata response bytes.
Compare per playback build or projection completion at matched workload and
serving revisions. At D+2 use complete billing days to check net Class A/B
requests and paid outbound bytes, and check for changes in storage precondition
errors, missing playback, raw decode or custody failures, and p95 latency.
Each avoided byte belongs to one savings estimate across SCA-4225 and SCA-3882.

Whole-pack reads still verify the full checksum and decode before slicing.
Range reads require an independently authenticated format.

## SCA-4225 Wave 1

| Runtime switch (default on) | Change label | Read path restored by `false` |
|---|---|---|
| `PLAYBACK_GCS_LIST_REUSE_ENABLED` | `playback_list` | List encoded chunks independently for each playback part. Reuse otherwise requires a completed listing for the same bucket, owner, conversation, prefix and bounds within the build. The listing proof expires after 15 seconds. |
| `PLAYBACK_GCS_DERIVED_LIST_SKIP_ENABLED` | `playback_derived` | Include the derived bucket in initial discovery. Skipping it requires fresh primary inventory that matches every requested immutable playback source fingerprint. Unstamped or mismatched sources use both buckets. Publication still validates using full discovery. |
| `PRIVATE_SYNC_VERIFIED_METADATA_REUSE_ENABLED` | `private_sync_metadata` | Reload private-sync chunk metadata before media reads. The shortcut requires a generation and metageneration from the operation's listing and preserves both conditions on the media GET. Framed receipts and raw coverage checks follow their live paths. A missing object or changed precondition retries through ordinary discovery and read handling. |
| `BATCH_STAGING_RECOVERY_METADATA_REUSE_ENABLED` | `staging_recovery_metadata` | Reload staging metadata before the second recovery-result read. Authorization, envelope size limits, authenticated decryption and erasure behavior apply on both reads. The shortcut also requires the existing `BATCH_ARTIFACT_METADATA_REUSE_ENABLED` control from #26249. |

Use `omi_gcs_read_http_total` by `bucket_role`, `method` and `event` to
count successful LIST pages (including empty pages), HTTP attempts, and
SDK retries on scoped chunk listings and verified private-sync reads. Bucket roles are `private_sync`,
`derived`, and `batch_staging`. Read methods are `list`, `metadata`,
and `payload`. The avoided-call counter records logical listing or GET skips.
Use the HTTP page series for the actual change in LIST request volume, since
one listing can span multiple pages. The replacement-call counter records
extra metadata and payload GETs. The `omi_gcs_wave1_events_total` counter
records stale listing proofs, fallback and application retry events by
`change` and `event`.

## SCA-6215 derived chunk route

`AUDIO_DERIVED_CHUNKS_SKIP_ENABLED` (default on) keeps encoded `chunks/` objects out of
`BUCKET_AUDIO_DERIVED`. No deployed writer routed chunks there: pusher served
`AUDIO_ARCHIVE_REGIONAL_CHUNKS_PERCENT=0`, and on 2026-12-18 `omi-audio-derived-uc1`
held no `chunks/` object, live or noncurrent. Readers still listed it on every chunk
inventory and probed it on every exact chunk read. That cost 3.8M empty LISTs and 2.3M
missing-object GETs a day. Writers (`regional_chunk_bucket`, the upload collision probe, the
post-merge delete sweep) and readers (`list_audio_chunks`, the pusher exact read, the
`NotFound` fallback) share `config.audio_archive.derived_chunk_bucket`, so a chunk is only
routed where readers look. Deletion, privacy purge and retention sweeps still cover the
derived bucket. Setting the switch to `false` on every service restores the dual-bucket
route for both sides. Readback: `omi_gcs_read_http_total{bucket_role="derived"}`
LIST and metadata attempts drop to near zero on pusher, backend-integration, backend-listen
and backend-sync.

## SCA-10534 regional listing join

`RAW_LIVE_REGIONAL_LIST_JOIN_ENABLED` (default on) applies when a conversation has more than 12
committed regional receipts. The inventory then lists the conversation's `raw-live/` and
`audio-outbox/` prefixes in the regional bucket once each, the second only when a manifest is
needed, instead of reading metadata per object. Receipts remain the only authority that a pack is
published. A listed object is used only when its path, generation and sha256 equal the receipt's.
Any other receipt is read individually and keeps that read's result or error. A failed, slow or
oversized listing is discarded whole. Manifest bodies are still downloaded and verified against
both listed versions. A manifest that changed after the listing is read again.

Set the switch to `false` on every reader, including the Go audio merge worker, to restore one
metadata read per object. Python readback:

    sum by (change, method) (increase(omi_gcs_read_calls_avoided_total{change=~"regional_(media|manifest)_list"}[1h]))
    sum by (change) (increase(omi_gcs_read_replacement_calls_total{change=~"regional_(media|manifest)_list"}[1h]))
    sum by (change, event) (increase(omi_gcs_wave1_events_total{change=~"regional_(media|manifest)_list"}[1h]))
    sum by (from_mode, reason) (increase(omi_fallback_total{component="audio_custody",from_mode=~"regional_(media|manifest)_list"}[1h]))

The first counts skipped reads and the second the listings that replaced them. `unmatched` and
`stale` events and the fallback counter show reads that returned to the per-object path. A reader
without list permission on the regional bucket reports one fallback per listing and keeps
working. Go reports the same outcomes in `omi_audio_merge_regional_lookup_total{object,result}`.
See the [change note](../listen_pusher_pipeline/changes/2026-12-23-regional-list-join.md).
