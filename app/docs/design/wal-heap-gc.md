# Durable WAL lookup for pendant custody (SCA-6336)

The active, retired and foreign lists (local_wal_sync.dart:157,300,306), published list (:2732) and inventory (wal_index_inventory.dart:8–19,130–132) share Wal identities. Reference slots cost roughly 4–8 bytes plus table overhead. The writer (wal_index_worker.dart:100) holds one normalized JSON map per durable token. Custody loads (pendant_ring_custody.dart:320,554,962,1337) create independent Wal objects for each durable read and sometimes another filename map. The number of overlapping reads and uncollected objects depends on timing. These paths explain multiple representations but cannot establish a fixed 2.5–3× Wal count.

Chunk/flush timers run every 75/105 seconds. Pendant processing runs every 10 seconds. A standalone proof parses the entire index for each ref, while snapshot validation parses it per operation or owned read. On a stable revision with N such calls per cycle, avoid N−1 reads and decodes on the first cycle and all N thereafter. Each avoided read saves a 50.8 MB UTF-8 decode, JSON object tree and 40,806 Wal constructions on the measured phone. A changed revision still incurs one full decode. Measure post-launch UI GC ms/s over 30 seconds (target <50), group heap MB and Home frames. Runtime timing savings require a phone measurement.

Keep the writer and disk format intact. Inside the index reader worker, project rows into immutable custody fields: stored or generated path, status, owner, file digest, live device, device, storage, frame count, storage bytes, download bytes/ring/sequence bounds, batch session and live ring/ordinal bounds. Retain ordered rows for recovery, last row by basename for snapshots, and first row only for duplicated names for standalone validation. Approximate 80–160 bytes per row for slots, objects and collection entries (3–7 MB at 40k), plus retained variable-length strings. Actual heap depends on filename and proof metadata. Mutating callers continue receiving fresh full rows. Partial-index repair needs full readable rows even on a projection request.

## Implicit state

One process-local projection belongs to the durable index revision. Capture the key under the same lock used for reads, worker writes, legacy/coalesced saves, backup, quarantine and initialization. Do not publish a repaired result under a later revision. Writes invalidate before touching disk; asynchronous proof checks fence the revision across file verification. File contents, current owner, feature gates and session checks remain live inputs, never cached proof results. Preserve duplicate order and full path for batch recovery. The default-on build switch OMI_CUSTODY_INDEX_LOOKUP_ENABLED restores per-call loads when false. Load errors, backup fallback and quarantine use the same reader as mutable callers.

Orphan reclamation and retention changes: NOT IMPLEMENTED. No evidence here establishes which orphan files can be discarded.

## Publish projections from durable worker writes

The phone measurement at 28e85a9ffb5 plus #27073 found 40,940 live Wal objects but 13 old collections in 10 seconds, and two receipt-index worker starts plus one custody decode in 20 seconds. The writer already has the inputs to all three reads. Build compact per-token custody fields and receipt candidates from the same encoded rows the worker writes. Recompute changed tokens only. Assemble in sorted token order to preserve first/last duplicate custody decisions. Receipt filename collisions suppress all matches; an invalid-but-bound row must still count toward the existing nonempty-index cursor decision while remaining ineligible for retirement.

Keep #27073's encoded row cache, SHA-256 check and empty-page fast path. Read main once into the existing byte buffer for backup, hash it and write those exact validated bytes. The census includes the temporary backup path, so even that path must receive only validated bytes. Only after the temporary backup replaces the backup path can the matching previous worker generation supply its receipt projection. A different digest requires the existing JSON validation and a disk fallback for backup bindings. A backup I/O failure suppresses publication of both projections even when the best-effort backup policy lets main succeed. Preserve receipt matching, backup flush and all retirement/deletion conditions.

The serializer captures the target path and the revision after invalidation under the save lock. Install a successful post-rename reply only while both still match. A queued save can invalidate during the await. Legacy saves, init, clear and quarantine discard installed projections. A failed main write publishes nothing, even if backup changed. Missing, foreign or unusable projections take the normal locked disk-read path. Cache successful fallback receipt reads per file and revision, after checking that the revision still matches. Reading and decoding run on a worker. OMI_WORKER_INDEX_PROJECTIONS=false disables publication and receipt caching. No file format or audio policy changes.

With two consecutive successful writes by the same worker, pending receipts and a custody proof should require zero additional index reads and zero whole-index JSON decodes. The backup copy still necessarily reads main once to preserve and verify its bytes. Transferring and assembling compact rows still allocates; GC time and Home frame timing require another phone measurement.

Cold reads of a valid main also share the decode across consumers, whichever asks first. Receipt maintenance never quarantines a bad index; readable-row repair stays with the custody or mutable loader. A new revision or a failed read can require another attempt.

## Recording census on large directories

The census keeps normalized path, byte count, mtime and ctime for every regular file. Even a historical non-audio filename can satisfy a reference. Only metadata sources retain their kind. The result needs individual orphan identities, strict frame counts, cached identity stamps and source/directory fences for the ledger. Support diagnostics export aggregates. Aggregating file identity away during listing would change missing-reference and custody answers.

A private worker lists and stats at most 64 application-held entities at a time, reduces them in enumeration order, and returns the completed census on isolate exit. The native directory stream has its own bounded read buffer. The worker counts directory summaries without retaining per-directory filtered lists and classifies candidates lazily with one reusable 64 KiB frame buffer. After each listing batch and at checkpoints in CPU-heavy loops it idles for three times the elapsed active interval. The accounting includes I/O wait. This limits sustained census load; it cannot bound unrelated app CPU. OMI_BOUNDED_RECORDING_CENSUS=false restores the list-first traversal. Best-effort filesystem observations, partial/error reporting, frame-cache keys, foreground gates and schedules retain their existing meaning.

### Local sizing and timing

Two matched runs per version on m5-mbp used the Flutter host test runner, the original sources from e4e0332c961, and 12,000 sparse 64 KiB audio files on APFS. A main index referenced one in five. All 9,600 orphans had a valid frame and started without a cached frame count. CPU is process CPU seconds divided by elapsed seconds, expressed as percent of one core. The sparse fixture and host page cache do not reproduce phone storage latency.

| Result | Original | Bounded |
| --- | --- | --- |
| Wall time per pass | 1.58–1.74 s | 4.78–7.16 s |
| Process CPU per pass | 1.14–1.25 s | 1.23–1.46 s |
| Average CPU | 66–79% | 17–30% |
| Process peak RSS above pre-pass RSS | 57–58 MB | 45–46 MB |
| Wall time extrapolated to 209,000 files | 28–30 s | 83–125 s |

The duty-cycle improvement trades elapsed time for lower sustained CPU. Total CPU work did not consistently decrease. Check the worst rolling 60-second process CPU, RSS, completion and source-change outcomes on the phone under capture. Longer passes leave more opportunity for a concurrent source change to defer adoption or reclaim.

A separate host Dart VM measurement used forced GC, 209,000 unique 134-character ASCII paths and the actual metadata class layout. The path-keyed metadata map retained 54.0 MB (258 bytes per file, including strings and table capacity). Keeping the corresponding raw-path File objects and entity list alongside it retained 94.8 MB total. The bounded traversal drops roughly 40.8 MB of that file-list/map peak in this model. These are decimal MB for the traversal inventory only. Orphan results, frame cache, source decoding, VM overhead and other app allocations also contribute to total peak. The phone's 205 MB of typed arrays cannot all be attributed to directory paths from its count alone.
