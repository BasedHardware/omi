# Orphan audio reclaim — step 1 approved on SCA-6336

## Approval and implementation

Keep orphan cleanup disabled until file recovery has shipped and passed upgrade tests on both iOS and Android.
The daily local report counts nonempty, finished audio files in Documents without a matching basename
in the authoritative SQLite index as `audio_files_outside_sqlite`. A missing index, an incomplete scan
or changed sources leave the count unknown. A file can still belong to a backup, journal or another
account. This count never grants permission to restore, upload or delete a file.
The first complete, stable and uninterrupted observation per app version and installation can
emit **Offline Sync Coverage** under normal consent and sampling. Its three counts partition
the files outside SQLite. A matching current-owner reference with no conflicting evidence
counts as ambiguous. Missing, conflicting and foreign ownership evidence counts as unknown
owner. The historical formats have no durable proof of non-submission, so the proven-unsent
count is zero even when a phone may have unsent files. A fourth number, the rows in SQLite,
suggests a lost list when it is near zero beside many files outside SQLite. The local version marker prevents
repeated attempts across sign-out. Non-reporting installations remain unknown. Index recovery
must never grant permission to release a pendant copy.

David approved step 1, the counts-only dry run. It is implemented on the stacked branch. Steps 2–4, including a new duplicate rule, quarantine and deletion, still require David’s approval.

The foreground recovery census supplies the observations. The first complete, bounded pass can publish once per launch and at most once per 24 hours. Build with `--dart-define=OMI_ORPHAN_RECLAIM_DRY_RUN=false` to disable. Incomplete passes accumulate diagnostic evidence until a complete pass. A persistent pending marker lets the next successful report identify process death during a prior attempt. A killed process cannot emit at the instant of termination.

Pull `Documents/orphan_reclaim_dry_run.json` from the app data container. The same report is sent to the structured local logger and registered aggregate fields flow through the existing consent/sampling path as **Orphan Reclaim Dry Run**. File predicates are evaluated independently of whole-pass gates so an off flag does not hide the size distribution. Source/age/file-predicate/proof buckets each partition the observed audio; blocking gates can overlap. A missing file referenced by a known row is diagnostic; an unresolved reference identity blocks completeness. Selected candidates are bounded by the existing 200-file pass cap. No writer lease or destructive queue is entered. Concurrent commit-time authorization is unobserved. Unknown server proof is null. Allocated bytes are filesystem allocation, not space guaranteed to be freed. Unsupported allocation probes or failed reads are unknown; the telemetry integer sentinel is -1. CPU measures process CPU during the census and may include simultaneous capture. The report file is published after recovery finishes using its directory stamp. Incomplete passes are written to `Documents/orphan_reclaim_dry_run.incomplete.json` at most every 6 hours, emit no dry-run event, and never replace the last clean report.

The same pass also measures the main WAL index (`wal_index_mix` in the report): rows and encoded bytes by one first-match class, and exact duplicate copies of old synced rows with their audio present (SCA-6336 prune design, measurement only). Its counts flow as **WAL Index Mix** with every written report — daily for a clean census, at most every 6 hours for an incomplete one — carrying `census_complete`. Nothing selects or removes a row.

 The December 2 phone inventory reports about 165,000 audio files absent from the current index, about 13 GB of audio in total, and 3.2 GB free. Absence from main does not establish absence from custody or identify the owner. No file-level evidence attributes this population to a particular producer or proves any specific byte recoverable.

## How an audio file outlives its row

* The live writer durably writes bytes at local_wal_sync.dart:1601 before it saves the index at :1638. Process death, failed admission or a failed save in that interval can leave only the file. For modern managed names, source lines 1558–1601 reserve a unique name and attempt to prepare a receipt. Receipt failure can still leave bytes. Those names have their own recovery protocol.
* Mobile batch capture writes a journal before admission and publishes asynchronously (mobile_batch_buffer.dart:250,359–371). Missing main membership during a pending seal is expected. A working file, journal or managed receipt reserves the bytes.
* The reader preserves readable rows from a partially invalid index, archives the damaged file, and may write a repaired main (wal_file_manager.dart, _loadIndex). Fallback to an older backup can also leave newer files absent from the loaded ledger. Temporary, backup and quarantined generations remain evidence.
* Retention can remove one of several rows naming a file and preserve the shared bytes (local_wal_sync.dart:2125–2160). This is correct and does not explain a wholly unreferenced file by itself. A transport-only synced row can still need a repair upload (local_wal_sync.dart:2590–2595).

## Existing reclaim

The foreground wake coalesces recovery and then invokes reclaim, with a 15-minute interval or two hours during streaming (wal_orphan_recovery.dart:58–92). Recovery can adopt at most 200 per pass and 400 per day. Reclaim independently requires the resolved orphan_audio_reclaim_off flag to be false; a missing flag retains (services/experiments/orphan_audio_reclaim.dart:4–6). It needs the same active generation/account, foreground admission, an exclusive cooperating-process lease, readable tombstone journal, complete preferences, complete census and an active memory snapshot (wal_orphan_reclaim.dart:16–133). Unreadable/changed metadata, missing reference identities, invalid schema rows, directory or stat errors, or skipped links can block the entire pass. A file absent from main might be referenced by another source or a case-folded alias.

Working files and unknown capture clocks are excluded. Only Documents candidates with both known capture time and mtime strictly older than 67 days pass the age rule (orphan_audio_classifier.dart:93–153). Recovery uses a 58-day window. Reclaim sorts oldest first, admits at most 200 per pass and batches five. After recording intent it rechecks preferences, directory/source stamps, memory references, file identity, age and sidecar type immediately before unlink (wal_orphan_reclaim.dart:135–230). At 200 per successful pass, 165,000 eligible files would require at least 825 passes. The phone's actual flag, completeness, age distribution and skip counts are unknown. CPU termination can interrupt a census before it reaches a decision.

## Proposed additional rule and rollout

1. Dry-run the existing predicates and separately count potential server-confirmed duplicates. Emit only counts and allocated/logical bytes by source kind, age, exclusion, completeness and proof class. Measure CPU, duration, free space, recovery backlog and interruptions. Do not infer cloud custody from a basename, timestamp, transport ACK, transcript, or another user's matching digest.
2. Admit a proposed duplicate only with an exact owner-scoped durable server-audio receipt covering these bytes (digest, length and capture identity), and only if the applicable synced-copy retention preference and window permit removal. Preserve Always, local-only, held, in-flight, playback-leased and unknown-owner files. Verify pendant ring/sequence custody, all journals and index generations; reject partial coverage and reserve working files. Existing code distinguishes a positive syncedAt from transport-only sync and local transcripts (local_wal_sync.dart:1960–1969,2222–2247). If historic rows cannot supply equivalent proof, keep those bytes. INV-CAP-1 takes precedence over space pressure.
3. After approval, canary a bounded same-volume quarantine. Under the existing writer/generation fences, recheck source stamps and file identity, persist intent and original location, then atomically rename the file/sidecar under a recoverable manifest. Crash recovery must reconcile every intermediate state, reserve quarantined names against new capture, restore without overwriting a new file, and let authorized playback/recovery find or restore quarantined bytes. Exercise reboot, logout, owner changes and low space first. Quarantine alone frees no disk space.
4. Only after a reviewed observation period and another approval, revalidate fresh custody, policy and identity before any purge. Bound bytes, files and CPU per pass. Expand from David's canary only after zero false positives, successful restore drills, stable capture and verified freed bytes. One kill switch stops new moves and purges; restoration remains available. Abort on incomplete evidence, unexpected playback/recovery misses or scope drift.

Incremental proven reclaim today is **0 bytes**. The device-wide audio total provides only an upper bound of about 13 GB; it includes indexed and indispensable recordings. Forecast bytes only from the dry-run eligible subset, then measure allocated blocks actually released after purge. No retention, quarantine or deletion change is implemented in this PR.
