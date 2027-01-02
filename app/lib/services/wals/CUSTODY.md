# Audio custody on the phone: one ledger, one uploader

Status: contract for the unified-custody change (David, 2026-10-22). It supersedes the separate
"Transcribe Later" upload path in `providers/local_recordings_provider.dart`.

## The rule

Every byte of captured audio that the server has not confirmed lives in exactly one durable WAL
file and sidecar. Flutter batches are owned by `LocalWalSyncImpl` (its durable index,
`wal_index.sqlite` or under the kill switch `wals.json` — see
[Durable index store](#durable-index-store-sca-6336) — plus the `.bin` files beside it). Android
background batches use the native journal while Flutter is absent. Every upload is serialized with
the shared `.lock` file, and only a validated server job completion or the existing explicit user
actions authorize deletion.

The Android background batch journal is a narrow exception to the uploader rule below: while
Flutter is absent, the native BLE service may append sealed Opus batches and its WorkManager worker
may upload and poll those batches. It uses the same app-private batch directory and WAL sidecar
format. Both native (Android JNI) and Flutter (Dart FFI) acquire OS `flock(2)` open-file-description
locks on `<file_path>.lock` before upload, recovery, or deletion and on `.budget.lock` for shared
budget admission, so only one engine owns a batch at a time even within the same Android process.
The native worker parks files when owner, token, cached sync policy, or network checks fail. It
deletes only when a `stored` receipt matches the current file’s SHA-256 digest. If the file changed,
it clears the old job and retries the upload. `android_bg_batch_journal_enabled`
starts off pending David's Dec 16 battery gate and real-device Android measurement.

### Upload receipts (SCA-7843)

For a successful HTTP 200 upload or completed job, read `audio_disposition` from the response
or the job's `result`. Conflicting fields, errors, partial failures and held audio never release bytes.

| Disposition | Phone action |
| --- | --- |
| `stored` | Allow cleanup only if the current file matches the uploaded digest. |
| `covered` | Stop retrying. Record transcript coverage only and keep the original. |
| `silence_proved` | Stop retrying and keep the original. Zero-frame clips contain no audio. |
| `unproved`, explicit null or missing | Stop retrying and keep the original, including empty legacy completions. |
| Unknown or conflicting | Keep the original and retry. |

A clean completion with `reason_code: conversation_deleted` ends retries and keeps the phone copy.
Non-storage receipts preserve existing evidence and never authorize retention or Free up space cleanup.

Flutter verifies the dispatched digest before cleanup. Native Android verifies it under the batch lock.
In the Android background worker a 409 defers that file for 24 hours across restarts, even with an
unreadable body. Only `sync_content_in_progress` keeps the normal short retry. Dead or expired jobs and 404/410 clear both native job handles and leave the audio for a
fresh upload. A polled `kept_on_device` also clears them and keeps the file for on-device transcription.

`covered` is not proof of stored bytes: the server also sends it when only the transcript covers the
audio. That is why `stored` alone allows cleanup.

There are exactly three audio paths:

| Path | What | Code |
|---|---|---|
| Live | frames streamed to `/v4/listen` | `services/sockets`, `services/capture` |
| Custody | audio the server has not confirmed, uploaded to `/v2/sync-local-files` | `services/wals` (this folder) |
| On-device | transcripts made on the phone from custody audio, posted to `from-segments` | `services/on_device` (a consumer of custody WALs marked `onDeviceOnly`) |

## Producers (who may add audio to custody)

All producers hand finished, durable files to the ledger through `LocalWalSync.addExternalWal`
after `ensureStorageAdmission`. None of them uploads, polls or deletes on its own.

| Producer | Files | Upload policy | Binding |
|---|---|---|---|
| Live safety copy | frames from the capture session | auto | `recordingSessionId` stamped at creation |
| Pendant ring / multi-file / SD / flash drains | chunks written by `persistDeviceChunk` | auto | server binds by time and device |
| Native recordings (`native_recording_intake.dart`) | `audio_omibatch*` files written by iOS/Android native code | see below | see below |

LittleFS multi-file sync uses a temporary packet spool while its durable WAL writer runs. It
reserves the maximum remaining spool bytes through the same disk-admission gate, and writes the spool at
full size before requesting BLE data, so a full disk cannot interrupt a read. A link with a small MTU
cuts the pendant's 440-byte blocks into several packets; the spool puts them back together. This firmware
deletes a file by itself once it has sent all of it, so the spool can be the only copy: one left by a
killed app or a full disk stays, named for its account, and is saved before the next read. Account
deletion removes it. Spool bytes confer no custody or permission to delete the pendant copy.
An older app version left a spool without an owner in the temporary folder. It stays there, is never
published, and goes with any account deletion.
A file is deleted only when exactly the listed length arrived, no block came twice in a row, a continued
read went on in the block the last one stopped in, and the pendant sent its end byte (a timeout is not one).
All of this is checked once more after the phone stopped listening. Otherwise what arrived is saved, nothing is deleted, and the
next read starts at zero. A checkpoint without a version is from an app that could stop inside a block, so its
read starts at zero too.
Lists, reads and deletes take turns. File numbers shift after every delete, so a DELETE follows a fresh
LIST and names a saved file by its start and size; a file that is missing there, not unique, or undated in
a list that did not show every file, is left alone. An owner-scoped pending cursor records the expected chunk
before index registration. After a restart, the cursor can advance only when the durable index
and the matching file digest prove the chunk was registered.

SD cards before 3.0.16 report how much they sent, not how much a phone saved, so that position is ignored.
A read continues only from this account's own checkpoint: committed after each saved chunk, never past a
packet that did not arrive whole, and checked by the digest of its last packet. Without one, or when
the card says it never sent that far, it starts at 0. What is left after a checkpoint stays listed, however short.
A read starts once nothing has arrived for half a second, so late packets of an earlier one cannot count.
CLEAR needs exactly the size that was read, without a packet that came twice in a row or is out of number, on the link it was read on, and counts only after the pendant's 200 answer.

Beside each checkpoint, `DeviceFileLog` notes which frames were saved, with their digest, and which reads
failed. Audio that is read again is compared with it and not saved twice. A file or card that fails does not
hold up the others. The app reads it three times, then once a day, until its size changes or a read gets
further than all before it. A person can always ask for it.

An ordinary live pendant shutdown can retain a tail even when every frame was sent over the socket.
When automatic cloud sync is allowed, that tail joins the pending WAL queue and stays off Home's manual list.
The transfer coordinator wakes after the file and index commit. A socket send alone leaves the retention
clock unset. Existing manual holds continue to require explicit action.

Native recordings, by marker (the marker is parsed in exactly one place, `BatchRecordingInfo`):

| Marker | Written when | Policy |
|---|---|---|
| `omibatch`, `omibatchphone` | the user chose Transcribe Later | `holdForUser`: never auto-uploaded; the user transcribes it from Home |
| `omibatchpark…` | native pendant capture while the live uplink is parked | auto after release and owner verification, or poll the job if its receipt matches the bytes |
| `omibatchphoneauto` | the phone mic had no network | auto |
| `omibatchlimitless` | Limitless flash drained in batch mode | auto (it may be the only copy) |
| `omibatchwatch` | Apple Watch recovery copy, one per minute | dropped when the live safety copy already covers it; otherwise auto |
| `omibatchoverflow` | on-device overflow | admitted by `services/on_device/on_device_overflow_intake.dart` as `onDeviceOnly` custody |
| pendant ring drain (on-device STT) | drained device audio while the user chose on-device transcription | `persistDeviceChunk(phoneOnly: true)` from `ring_storage_sync.dart`; stamps `onDeviceOnly` and `capturedOnDeviceOnly` |
| server `kept_on_device` (phone-first free tier, SCA-6157 C) | an upload the server refused for the monthly allowance and did not keep | `keepOnPhoneForAllowance` (upload answer or job poll) moves the uploaded WAL back to `miss` with `onDeviceOnly` and `keptForAllowance`; the runner transcribes it with no opt-in; only `releaseKeptAudioForUpload` ("Use This Month's Minutes") returns it to the upload path. One linked to a conversation (`isLinkedAudioKept`) is never transcribed here, because that could make a duplicate; only an upgrade sends it (`releaseLinkedAudioForUpgrade`: all of it on a plan without a monthly limit; newest first, those whose recorded length fits, on the first read after a free account that was out moved to a limited plan, and the rest stays). A new month releases nothing, and a copy with `serverAudio` proof is never sent. On a phone with no speech engine an upgrade also sends the unlinked kept recordings (`includeUnlinked`), because nothing else can transcribe them. Until then the kept card counts linked recordings (`linkedKeptSeconds`) and offers only the upgrade for them. `capturedOnDeviceOnly` is set false (not null) so `repairLegacyImportedCustody` cannot clear the custody. The same keep runs without an upload (`keepIfKnownOutOfMinutes`) when a subscription read from the last 15 minutes, in this UTC month, said the free account has 0 cloud seconds left. A recording with a record wait and no linked conversation uploads instead, because only the server knows whether it already holds the audio. A row an older build saved with both returns to the upload path on load |

The first locked-park cut retains the live recording ID for handoff reconciliation.
Later cuts carry the same owner and an explicit `postHandoff` stamp. Both native upload
and Dart retry omit the recording ID so the server can bind by capture time. A missing
ID alone never establishes a valid park stamp. The Android background journal uses
`post_handoff` for the same distinction. Neither marker is an upload or deletion receipt.
An unpark after the configured conversation timeout mints a fresh listen and safety WAL
identity while BLE stays subscribed.

Overflow discovery runs before native migration retires the legacy owners file, and also in
`OnDeviceRunner` (foreground and background). This replaces the old dependency on the Home
provider's scan: keeping that dependency would strand overflow once Home becomes a ledger view.

## Invariants (each has a test)

1. **One uploader per engine.** Flutter uploads only through `LocalWalSyncImpl` and
   `SyncUploadGate.upload`; the Android background batch worker is the sole native exception when
   Flutter is absent. A lint-style test fails if another file under `lib/` calls
   `SyncUploadGate.upload`. It also forbids direct `uploadLocalFilesV2`, `fetchSyncJobStatus`, and
   the custody endpoint path outside the ledger and HTTP-client namespace. Native upload is
   serialized with Flutter by the same kernel file lock.
2. **Delete only on confirmation.** A custody file is deleted only when a completed upload proves storage of those bytes,
   when audited audio receipts cover it, when the user deletes it,
   or when a Watch copy is proven redundant (invariant 5), when a pendant playback copy (never
   custody; [below](#pendant-playback-copies)) ages out, or under the narrowly scoped
   [stranded-orphan exception](#stranded-orphan-reclaim) to INV-CAP-1. Undo on Home's recording bar is a user
   delete: `LocalWalSyncImpl.discardRecording` (`wal_discard.dart`) drops the live tail and the
   WALs of that one recording session, never another recording's. A WAL of it that is uploading
   is not interrupted; it is never picked for upload again and is deleted once that upload settles.
   With PostHog `custody_durable_audio_release` explicitly true, the phone releases an Omi
   safety WAL into synced retention after writer-proved original and manifest receipts cover
   every source ordinal and the independent per-frame digest audit matches the local bytes.
   `audio_custody` supplies independent proof. A `capture_committed` range contributes only
   where explicitly bound to committed original-audio evidence. Legacy transcript-only
   receipts remain readable. The socket owner, device capture root, mono channel, clock epoch
   and supplied recording session must match. A server recording rollover can retain the
   phone session only through an explicit client-session binding on the writer receipt.
   Custom STT sockets do not negotiate receipt release. Gaps, conflicts and unknown mappings keep
   the repair path open. Receipt ranges are journaled durably per owner in shadow and serve.
   In-flight, manual and on-device WALs are excluded. The WAL index must persist synced
   retention successfully. Only the existing retention policy deletes bytes. The existing
   saved-transcript confirmation for a captured Live Custom STT session continues to honor
   the user's upload choice. Unknown/false keeps the existing confirmation behavior.
   Phones with that flag on count each WAL's audit result (`agree`, `disagree`, `digest_mismatch`,
   `unknown`) and each persisted receipt release, and send the counts to the fleet beacon
   (`custody_audit_fleet.dart`, [contract](../../../../backend/telemetry/README.md#wal-custody-audit)).
   PostHog receives nothing. Counting never delays or changes a release.
3. **Owner before anything.** A WAL's `ownerUid` is set before it is listed, played, uploaded or
   deleted. Watch copies take the owner from their iPhone receipt.
   Native batch and overflow writers receive a directory with a durable account receipt before
   capture. Intake records the owner beside each sealed file before moving it into the WAL store.
   Legacy receipts and indexed owners survive account changes. An older unindexed file without a
   receipt needs a verified sign-in, a matching container and both a phone start and a filesystem
   birth time more than ten minutes after sign-in. A clock disagreement over five minutes, a
   missing birth time, an ambiguous boundary or an invalid receipt keeps the file on disk. Intake
   retries unavailable sign-in evidence on the next pass. Watch and locked park keep their
   dedicated receipts. New ownership is never assigned while signed out.
4. **Idempotent intake.** Registering the same native file twice is a no-op, keyed by file name.
   A file already uploaded under the old path (its job id in the legacy `localRecordingJobs`
   sidecar) is registered as `uploaded` with that job id, so the shared poller finishes it rather
   than uploading it again. Malformed jobs are quarantined once in
   `localRecordingJobsCorrupt`, with telemetry; intake proceeds with an empty job map.
5. **Watch copies are not a second transcript.** The ledger keeps a live-coverage journal: the
   wall-clock ranges of Watch audio that the phone received live and made durable in custody.
   Clock coverage never authorizes deletion. When the full interval overlaps confirmed
   live audio, keep the Watch file for manual review without posting a possible duplicate.
   A fully overlapping unconfirmed local interval defers upload for up to 30 minutes after
   iPhone receipt. Any gap keeps ordinary automatic recovery. If `watch_copy_dedupe_off`
   is true, unknown or unreadable, also keep and upload. The owner-scoped v4 journal keeps
   durable and confirmed ranges separately for seven days. V3 local ranges can still defer
   recovery. Ranges are written only after the file and index are durable.
   Watch live frames are retained even after socket sends (a send is not server confirmation).
   Before judging a new Watch receipt, intake checkpoints the live Watch tail without ending its
   capture session: the 60-second receipt can precede the ordinary 105-second disk flush.
6. **Home shows only what waits for the user.** Home lists `holdForUser` recordings only, one row
   per file, including accepted jobs in the processing state. A manual recording keeps its hold
   until the job completes (or the synchronous result completes); failure leaves the hold in place
   for another explicit retry. Acceptance wakes the shared coordinator to reconcile even when
   automatic uploading is disabled. This replaces acceptance-time release to preserve Home recovery. Everything else is visible on the Sync page, as every other custody WAL already is.

The native inbox lives under Documents. After a container move, intake saves the old path for
upgrade checks and repoints capture to the signed-in account's inbox in the new container.

On-device transcript exports send one from-segments request of at most 500 segments. A longer group
splits between recordings; one recording over the limit keeps its audio and waits. The chunked continuation export (flag
`clients_from_segments_chunks`, never served) is retired. A WAL that still carries its prepared
snapshot (`on_device_prepared_upload`) is rejected once with `continuation_disabled`: the snapshot is
dropped, the audio file stays, and no speech model or upload runs. Guard:
`unit/on_device_runner_test.dart` prepared-snapshot test.

## Durable index store (SCA-6336)

`wal_index.sqlite` in Documents is the durable WAL index and holds the pendant ring custody
checkpoints (`pendant_custody_checkpoints`, SCA-7213). `wals.json`, `wals_backup.json`,
`wals.journal` and `pendant_ring_custody/custody_*.json` are the rollback copies.

- **Commit = durable.** Every ledger delta is one `BEGIN IMMEDIATE` transaction with
  `synchronous=FULL` (WAL mode), on a short-lived connection in a background isolate. An index
  commit licenses pendant ring ADVANCE and receipt retirement, so it must survive power loss, not
  only an app crash. No `WalIndexWorker` runs and `wals.json` is never rewritten while the store is
  authoritative.
- **Identity.** Rows are keyed by `(owner_uid, file_path)`, or the device-storage coordinates for
  rows without a file, as `WalIndexRebaser` keys them. `Wal.id` collides and is never a key.
- **Two writers.** The foreground engine and the headless on-device engine share the store.
  Each commit carries the generation its ledger last saw. If no other engine committed since, the delta is
  written as is. Otherwise it is rebased field by field, with exactly `WalIndexRebaser`'s rules: a removal
  needs the stored row to equal its original, and a field both engines changed fails the whole
  delta (`WalSqliteConflict`), which stays pending.
- **Import.** The first foreground launch with the store on imports the JSON index once, through
  the normal JSON reader (journal replay, backup fallback, quarantine), inside one transaction
  whose row count is verified before the authority marker commits. The JSON files are left as
  they were. A pendant checkpoint is imported from its JSON file on its first read; a stored
  row always wins over the file.
- **Readers.** Every reader that grants authority uses the store alone: ledger load and
  persistence, receipt retirement (one FULL-sync store stands for both JSON generations), and the
  custody index for pendant and legacy ring proofs (a projection mirror advanced by each commit,
  rows in their JSON insertion order). Readers that only withhold deletion read the store and
  every JSON file: the purge snapshot, the batch-journal purge and the orphan census (store rows
  and checkpoints). A name only a stale JSON copy holds can keep a file, never release one.
- **Duplicates.** Rows that share an identity collapse to one stored row (import keeps the
  last). A custody proof whose file had duplicate rows can therefore fail where the JSON index
  passed it; failing keeps the pendant's audio.
- **Kill switch `wal_sqlite_store_off`.** Read once per foreground launch; false, absent or
  unreadable keeps the store. The headless engine never reads it: it uses the store exactly
  when the on-disk authority marker says so. True on the next foreground launch writes every row
  to `wals.json` and `wals_backup.json`, removes the stale journal and writes every checkpoint
  back to `pendant_ring_custody/`, all inside one store transaction that then clears the marker.
  **Runbook:** flip the flag true, let affected phones launch once, then roll code back. A code
  rollback without the flip leaves an older build reading the pre-import `wals.json`. Turning the
  flag back off imports the JSON index again in full.

Coverage retry timing lives in `Documents/wal_coverage_waits/` as a per-owner
`walCoverageWaitsV1.<ownerHash>.json` snapshot and a matching `.jsonl` delta log.
These files carry no authority to delete audio. Sign-out and account reset clear
the entire directory. Account deletion clears only that owner's files and legacy
preference, and startup repeats that cleanup for every tombstoned owner in case
deletion was interrupted. Purge failures emit `wal_coverage_purge_failed`.

### Working set (SCA-6336 PR 2)

While the store is the index, the phone ledger holds only its working set in RAM: every
resident row (`WalSqliteStore.residentRow`: anything not terminal, held for the user, on-device,
a playback copy, a batch hold, held unsent by a conversation deletion or unconfirmed) plus the newest
200 terminal rows (`walWarmTerminalRows`). Every older terminal row is *cold*: it stays in `wal_index.sqlite` only.
The boundary is fixed per load (`WalFileManager.sqliteColdBefore`); the JSON index (kill switch)
always loads every row. `wal_working_set.dart` owns it.

- **Nothing is lost by not loading.** Deltas only write rows the ledger changed or removed, so a
  cold row is never rewritten or deleted by a save. A full-snapshot writer replaces only the
  working set (`replaceWarm`).
- **Writers of history read it in first** (`_hydrateCold`), so their existing rules run unchanged:
  retention (every confirmed phone copy the sweep could delete), Manage Storage "Free up space" and
  "Delete everything" (`prepareStorageClear` and the delete-all paths), account purge and the
  deleted-account purge at load (by `owner_uid`), a duplicate intake (`addExternalWal`, by
  `wal_id`) and a user delete of a history row. Rows read in and kept are evicted again
  (`_evictCold`) only when clean: no pending change, not uploading, leased, claimed or resident.
- **File references count cold rows.** A file another row names is never deleted: the deletion
  paths also count cold rows naming the file (`coldFileReferences`). A reference is a row's
  `file_path` basename, case-folded; a reclaimed row (`file_path=null`) names nothing, as in
  existing-install retention. A count the cold set changed under is read again; a count still
  unknown is never zero: the delete keeps the file and the row, and retention defers its pass.
  The orphan census, receipt purges and batch-journal recovery already read every SQLite row,
  every owner.
- **Census touch hold.** `captureRecordingCensus` starts only after 10 s without a screen touch
  and pauses while the user touched within 2 s; it delays the scan, never changes what custody keeps.
- **Confirmed-copy reclaim.** Existing-install retention reclaims cold rows straight in SQLite
  (`file_path=null`, `audio_reclaimed=true`) after their unlink. A hydrate waits out a running pass
  and reads again if one ran meanwhile, so the ledger never adopts, or writes back, a path already
  unlinked.
- **Sign-out.** Ownerless cold rows are stamped with the signed-in account in SQLite, as the
  ledger stamps the rows it holds at sign-out (native batch receipts excepted, as at load): first
  when that account's ledger loads, so an interrupted sign-out leaves none, and again at sign-out. The next load and
  every cold read wait for that write, so the next account never lists them. A row whose stamped
  identity is taken is a twin of that account's row (same file or device slot): the twin's row is
  dropped and its file stays with the owning row, so no later stamp, load or export can re-key it to
  another account. Sign-out records the outgoing uid in `wal_owner_stamp_pending_uid` unless an
  earlier stamp is pending. Settings sign-out and onboarding's "Use a Different Account" both
  leave that key on disk throughout the reset. Only a committed stamp clears it.
  While it is pending, a load stamps with that uid, never the signed-in one, and cold reads list
  no ownerless row to anyone, as after a failed write in the same process (native batch receipts
  excepted: never admitted without an owner, intake resolves theirs).
- **Native intake.** Before resolving any owner, intake reads every cold row naming a listed
  `audio_omibatch` file, any owner, into the ledger (`readNativeFilesFromHistory`), so a file
  another account holds in history keeps that row's ownership and a same-owner re-intake is a
  duplicate, never new audio. A duplicate gives back the storage it reserved.
- **Source-frame ordinals.** A capture root is one process's UUID, so cold rows from earlier
  launches never share it; an evicted row's high-water mark is kept in RAM so a root never reuses
  an ordinal in-process.
- **Background.** Nothing scans cold history while the app is in the background: retention
  sweeps (one ends every upload pass) keep to the working set, and a file whose cold references
  are then unknown is kept; cold copies are reclaimed by the next foreground sweep, as
  existing-install retention does. Low-disk relief still reads. The Offline Sync summary is read
  lazily, when a screen shows totals. A new recording (started at or after the boundary) never
  needs a cold lookup; native intake still reads cold rows for files the ledger does not hold.
- **Row keys.** Each row keeps its `walRowKey`, rebuilt only when an identity field changes; the
  working-set load and cold reads build it on the SQLite worker. The shadow-key set is rebuilt
  only when a row joins, leaves or changes.
- **Readers.** The read-only worker returns Offline Sync history and eligible playback files
  in detached, read-only pages of at most 100, ordered by descending start and row key. Playback
  combines all pages for the signed-in account before choosing a device and checking coverage.
  Grouped totals and Manage Storage amounts share one cursor pass. The paced census worker
  streams all owners' rows into reference metadata on its own read-only snapshot, keeping its
  cancellation and directory fences. A cached true for `wal_worker_mutations_off` restores the
  previous list reads as well as cleanup. Neither path admits history pages into custody.

## Synced retention policy

When admission observes less than 1 GiB left after reservations and the proposed write,
Activity and live capture warn even on Always. This advisory does not pause or retry uploads.
Below 512 MiB the write is refused. Abrupt drops can skip the advisory interval.

Confirmed audio stays on the phone after release so recent conversations play locally. Which
retention applies (ruling David 2026-11-29):

- **"Always"** (`unlimitedLocalStorageEnabled`): nothing confirmed is deleted automatically, under
  either policy.
- **New installs** (`localAudioRetention == recent`, set on the first launch of a not-yet-onboarded
  install): `LocalAudioRetention` deletes confirmed audio (`server_audio`, `synced`, `syncedAt > 0`) once its
  recording ended more than 7 days ago and it was confirmed more than 24 hours ago. Then the oldest
  go until retained audio fits 2 GB, and below 2 GB free the oldest go until 2.5 GB is free. A
  PostHog payload `local_audio_retention` (`days` 1–30, `cap_mb` 256–10240) tunes it.
- **Upgraded installs** keep the legacy Auto-Remove preference and window unless
  `synced_audio_retention_existing_off` resolves explicitly false (SCA-6336, David Zhang,
  2026-12-16, comment `01a27caa-e962-7bfd-83f7-d0d54d787c44`). Only confirmed disk
  `.bin` copies at least seven days past confirmation qualify. The 2 GB target and low disk
  never override that floor or the 60-day speech protection. Transcript-only copies
  stay protected at all ages. Playback leases, exports, live receipts,
  user holds, local results and shared basenames block removal. True, absent or unreadable
  restores legacy behavior. Neither switch restores bytes already deleted.
  The SQLite sweep uses the confirmation index and checks the generation under the SQLite
  writer lock. It needs no directory walk. After unlink the row keeps its metadata with
  `file_path=null` and `audio_reclaimed=true`. On interruption a later eligible sweep can
  finish a missing file. An unexplained missing path still blocks the orphan census.
- **Kill switch** `local_audio_retention_v2_off` (only `true`) puts new installs back on the 30-day
  sweep after confirmation. The payload's `low_disk: false` turns off low-disk eviction. Values are
  clamped, and anything malformed keeps the defaults.
- **Cost.** Retention runs after the ready gate, never before it. Sizes come from the index
  (`storageTotalBytes`, else the codec rate). A file is statted only when the cap or low disk is in
  play, and then only for rows the age rule keeps. With SQLite, retention and account purge send
  the writer a snapshot of warm names and keys. It counts these and all other stored paths once,
  including other owners, then releases at most 25 rows per request. The ledger checks leases
  and pending writes before dispatch. A changed memory snapshot permits up to three recounts.
  A changed SQLite generation stops the batch before unlink. Only acknowledged rows leave the
  ledger in the ordinary delta save. Missing files can be completed on retry.
- **Cleanup rollback.** A cached true for `wal_worker_mutations_off` restores the previous
  retention and account deletion paths. Missing or unreadable values keep worker cleanup on.
  The JSON store retains its original deletion path. This switch changes where cleanup runs
  and leaves all retention windows and account ownership rules intact.
- **Uploads with speech and no recovered text** keep their synced phone audio for 60 days after
  server confirmation under either age policy. A positive job verdict protects all member WALs.
  Under the recent-audio cap or low disk, those copies are evicted after other eligible copies.
- **Transcript-only releases** stay protected under every policy.
- **Playback copies** age out after 7 days under every policy, "Always" and the kill switch
  included. A copy whose file is missing is dropped at the next sweep.

Under every policy, retention never deletes:
- custody (waiting, uploading, failed, refused, `syncedAt == 0`);
- Transcribe Later holds;
- on-device pending audio;
- files the player has leased (`leasePlayback`);
- the audio of an on-device result (`onDeviceConversation`). Its only copy is on the phone,
  because from-segments uploads text only.

Guard: `test/unit/local_audio_retention_test.dart`.

### Transcript-only releases

Coverage by the saved transcript tolerates 30 s without text at each edge and in every gap
(`walTranscriptPauseToleranceSeconds`), so it can hide words the server never received. It still
suppresses the repair upload, but it is no proof that the server holds the sound.
`Wal.audioEvidence` (index key `audio_evidence`) records what is known:

- `transcript_only`: released by coverage alone.
- `server_audio` with `custody_sha256`: exact receipts audited against the local frames,
  or a proved upload disposition bound to the matching dispatched stream.
  Old `server_audio` alone, completed processing and returned conversation IDs are insufficient.
  On receipt polls, the requested, returned and current job IDs and file count must agree.
  Retention and Free up space recheck the digest before unlinking. A replaced file stays local.
  The receipt journal holds only some minutes of audio, so the proof is copied to the row when it is
  seen, with the release flag on or off. Proof can also arrive after the release. Evidence never
  releases or uploads anything by itself.
- Absent: nothing has judged the row, or an app version without the field wrote it. A released row of
  a conversation with no accepted upload (`uploaded_at == 0`) then counts as transcript-only. It stays
  `synced`, so it is never uploaded again.

A transcript match can stop uploads but cannot prove the server has the audio.
Automatic cleanup, "Free up space" and Watch deduplication preserve originals without
byte-bound proof, including old, unknown and live Custom STT rows, even after
the 60-day upload window closes. These copies can exceed the normal space target.
The disk reserve may then block new recordings. A later verified audio receipt restores
ordinary retention. Explicit user deletion, including "Delete everything", still works.
An old 202 can leave `uploadedAt` set even after a failed job. A later text match can set
`syncedAt`, so neither timestamp authorizes removal. See
`test/unit/wal_transcript_only_release_test.dart`.

## Pendant playback copies

Ruling David 2026-11-29 amends rule 2. On installs with the 7-day policy, live pendant frames the
socket delivered are no longer dropped at once. `pendant_playback_copy.dart` appends them to rolling
5-minute files in the app cache (`omi_playback/`, outside Documents), indexed as `playbackCopy`
rows (`synced`, `syncedAt == 0`, id `playback_<device>_<start>`).

A copy is never custody:
- it is never uploaded, stamped into a conversation (`_canStampConversationWal`,
  `stampConversationId`), judged for transcript repair (`_captureCommitEligible`) or counted as
  pending;
- the orphan census never sees it.

Retention deletes copies by recording age, the cap and low disk, before any confirmed audio.
Sign-out deletes them, and account purge removes them with the account. An OS-cleared file is a
missing file: playback falls back to the server and retention drops the row.

INV-CAP-1: the writer runs after acceptance and delivery, off the capture queue. A disk or write
failure drops the copy, never a frame. It never takes an admission reservation and never sets
`_pendantBlockedByStorage`. A new file needs the 512 MiB custody reserve plus 1.5 GiB free.

No copies are made while frames are already kept: "Always", local STT and on-device routes, or
phone-only sessions. Phone mic and Watch already keep live safety copies.

Kill switch: PostHog `pendant_playback_copy_off` (only `true` stops new copies).
Guard: `test/unit/pendant_playback_copy_test.dart`.

## Local playback (reader only)

The conversation player plays the phone's own recordings when they hold a whole conversation
(`lib/services/playback/`, ruling David 2026-11-29). It is a reader: it never uploads, stamps,
releases or deletes a WAL, and it reads only rows whose `ownerUid` is the signed-in account
(invariant 3). Files are matched by the conversation's snapshot stamp (`conversationId`, or the
on-device result id), otherwise by a trusted capture clock (never an estimated `clockRun`, never a
row stamped to another conversation), one device per conversation. Spans are built exactly as the
server's playback artifact builds them, so transcript taps and follow use the same mapping. Each
file is clipped to the conversation, and a head overlapping the previous file is trimmed, so audio
never plays twice.

Drift guard: local audio must be within 2% of the server's `capturedDuration` when one exists.
Without one, it must start and end within 2 s of the conversation. Partial coverage, drift or a
missing file plays from the server. Audio only this phone held, with a file gone, shows "Audio
unavailable". Decoded WAVs are temporary and deleted with the
player. Kill switch: PostHog `local_conversation_playback_off` (only `true` disables).
Guard: `test/unit/local_conversation_audio_test.dart`, `test/widgets/conversation_local_playback_test.dart`.

## Exclusive live conversation cuts

A conversation close uses `finalizeAndSnapshotSession` followed by `stampConversationSnapshot`,
not a later time-range scan. Admission synchronously seals the current frame buffer and reserves
eligible WAL object identities before queued disk I/O. Reserved memory rows cannot extend with
subsequent ingress, and unresolved earlier cuts cannot be claimed by a later conversation. Tokens
are bound to one ledger, owner and account generation; reconstructed rows or another ledger do
not inherit their authority. Generic lifecycle/checkpoint finalization remains separate.

A stamp establishes lineage, not transcript coverage. Existing coverage/receipt confirmation and
retention rules still decide whether a copy leaves Pending. Uncertain Process Now results remain
unlinked and recoverable. `unit/conversation_wal_snapshot_test.dart` covers queue barriers,
post-cut ingress, same-second cuts, owner changes and durable source coordinates; the capture
architecture documents the per-conversation close lifecycle.

When Listen splits one capture into several cards, each `conversation_session` event names a session
and its card. A new file linked to that card is uploaded with that pair when it lies wholly inside the
card and at least two seconds of frames from both edges. The card starts at its event or, when the
event came late on the same connection, at the previous card's cut, and ends where the next named card
starts. Listen usually names that card only after it closed this one, so until then the edge is this
card's own cut and its last file gets no pair. Frames are counted, so a clock change does not move an
edge. The owner and the source device must be the ones at the event. The row keeps the capture session
in `source_recording_session_id` and stores the upload session in `recording_session_id`, so an earlier
version retries the same pair. Both upload paths wait until the pair is on disk. Any other file (near or across an edge, event missing, order of the cards or
start of the next card unknown, reloaded or already offered for upload) keeps the capture session with
its card, and the server decides. A saved pair is never changed afterwards.

A file with `parked_without_session` has no capture session, so it takes neither a pair nor a card. That
park also ends the known pairs: files of the same card sealed before it, or before Listen names the card
again, keep the capture session.

## Recordings of a deleted conversation

A confirmed conversation deletion leaves a marker in preferences until its cached copy is gone. Before the
marker goes, each row linked to that conversation is saved with `on_device_upload_failure:
conversation_deleted`. A waiting row becomes `synced` with `conversation_deleted_unsent` instead, because the
server never took it. `conversation_deleted` alone does not say that the server took a file: a row that was
not waiting because of a refusal, a limit or the choice to keep it on the phone gets it too, and its status
stays. A row counts as the account's by the rule that admits it for upload (`_walOwnedBy`), so rows without an
owner and `legacy` rows are marked too. If that write fails, the marker stays. Neither upload path sends such
a row, including after a restart or when its accepted job later disappears. The mark and a discarded recording
are checked again right before dispatch. The file stays and Offline Sync lists it until the user removes it,
because the server never confirmed its audio. Automatic retention does not reclaim it.

A park or background file without a capture session names no card, and the server would make a new card
from it. So a deletion also saves when the pendant recorded the card (`deletedConversationTimes`), and
such a file is held and marked the same way when it shares any time with it. A file that also reaches the
card before or after it is sent, if at least 2 s of it on that side lie in no deleted card: starts are
whole seconds, so less can be rounding. A file is also sent when a kept card is around the deleted one,
when the card's time is unknown, when it was not recorded by a pendant, or when another pendant card lies
inside it. The time outlives the marker, because an open or native file joins the ledger later.

The card next to a deleted one may load only later, for example after a restart or from an older page. Then
the saved time gets the edge it lacked (`keepConversationsNextToDeleted`), and a file held by its time alone
becomes waiting again, once, by the same rule. A loaded card that shares 90 % of a deleted time can be the
deleted card under a new id, so it changes nothing for that time. A file linked to the deleted card, a file
inside the deleted time and a file the server took, also after its job is gone, are never released. The first
mark on a row stays for that reason: a file that was being uploaded at the deletion and did not arrive keeps
`conversation_deleted` and stays on the phone. A file whose saved time is gone stays too: only the newest 200
deletions keep one.

Not covered: a file the server took before the deletion, a deletion made on
another device, and audio outside the time the card had when it was deleted. Guard:
`unit/conversation_wal_snapshot_test.dart` and `providers/conversation_pending_delete_test.dart`.

## Server contract used

`POST /v2/sync-local-files` with the existing parameters (`conversation_id`,
`recording_session_id`, `audio_start_seconds`/`audio_end_seconds`, capture evidence and geolocation
headers). The server binds by `recording_session_id`, otherwise to the conversation closest in
time, otherwise it creates one. No backend change is needed.

The authenticated mono Listen socket opts in to `audio_custody`. Both receipt types enter
`CaptureCommittedJournal` through the WAL buffer queue. The phone audits each proposed release
against the local length-prefixed frames before applying synced retention. S1 source frame ordinals already in the ledger are sent by
`captureEvidenceUploadHeader` on both batch and single safety-WAL uploads; legacy/unpositioned
WALs omit claims rather than deriving them from wall clock. Batch must apply L1 coverage before
the legacy coverage trim is deleted (plan C, C11).

## Owner delete of an uploaded recording

When the owner deletes an `uploaded` row that has a job handle, the phone also cancels the server job
(`DELETE /v2/sync-local-files/{job_id}`, `wal_server_cancel.dart`). Batch (`bp_`) and legacy handles
both go there; the server erases a legacy upload's cap holds.

- **Order.** The job id is written to a durable tombstone before the local file goes. If the
  tombstone cannot be saved, the recording is kept.
- **Retries.** A 409 (the job is being processed), an offline phone or a server error keeps the
  tombstone. Later reconcile passes retry it, backing off from 5 min to 6 h, until the server settles the request.
- **Siblings.** While a cancel is unanswered, the job is not polled. Rows that shared the upload
  but were not deleted keep waiting. Once the server confirms the fence, they return to `miss`
  and re-upload on their own.
- **Already processed.** That answer clears the tombstone, and the normal poll acknowledges the
  siblings.
- **No re-upload.** A cancelled recording has no file or row left, so it is never re-uploaded.

## Guards

| Invariant | Behavioral guard under `app/test/` |
|---|---|
| 1 | `unit/local_recordings_auto_upload_test.dart` (lib source scan) |
| 2 | `unit/l5_capture_committed_test.dart`, `unit/wal_transcript_only_release_test.dart`, `unit/local_wal_sync_test.dart` (discardRecording), `unit/wal_upload_resilience_test.dart`, WAL reconcile/retention tests, `unit/watch_custody_dedupe_test.dart`, `unit/native_completion_surface_test.dart` |
| 3 | `unit/local_recordings_owner_test.dart` |
| 4 | `unit/local_recordings_auto_upload_test.dart`, `unit/sync_poll_storm_test.dart` |
| 5 | `unit/watch_custody_dedupe_test.dart` |
| 6 | `widgets/phone_custody_home_render_test.dart` (real conversations page) |

## Upload refusals and attention

HTTP 503 `record_capture_pending` asks the app to retain the submitted WALs.
The upload gate applies the response body's `retry_after_seconds` to that recording,
using the WAL upload group (conversation, session, batch family, location).
Each refused file uses the larger of Retry-After and the body hint, doubling
on repeated refusals up to 24 hours. The signed-in account's waits survive
restart. A typed 409 privacy refusal parks the file immediately. A new
409 `record_capture_conflict` or `record_capture_byok_conflict` instead allows one
retry of the submitted file after 24 hours: the owner can turn their own key off.
The server checks ownership, keys and coverage again on every attempt.
Only an explicit privacy 409 parks a file. An own-key park
left by an earlier build stays. A 503 is temporary: at least 72 hours
after the first refusal it moves the submitted file to one retry every 24 hours.
Any subsequent 503 keeps that
daily delay. A request consisting entirely of daily probes does not extend
the recording-wide wait for unsent files. Within a pass, files on a daily
probe go after all other pending audio and never share its requests, so a pass
that is cut short sends unseen audio before asking about refused files again.

A job that fails after the server held its file for the monthly allowance (`failedHold`) puts the file on
the same daily delay, because the answer does not say whether the hold only expired.

Only a file with a known capture time, in the last 3 days before
`serverSyncLookbackSeconds`, keeps its oldest-first place. Earlier parks have no stored
reason: a privacy refusal that followed a 503 wait left the same row as a park
made by a 503, so the app never uploads them on its own judgment. Once cloud sync
is confirmed on, a full sync pass asks the privacy check below about each such
recording once, oldest first: at most 10 every 15 minutes and 100 in 24 hours per
signed-in session, saved before the first request. A phone clock moved ahead can free that limit early. Allowed files join the daily
retry. Refused files stay parked and are not asked about again. No answer ends the
batch and waits at least an hour. These requests say the park has no stored reason, so the
server reads a cloud sync setting the account never chose as on. A park with a known privacy reason
never sends that, and neither does a recording with any such file. Files without a conversation and session, or past
the server's 60-day limit, are not asked about. `mobile-parked-recording-recheck-off=true`
stops the checks. The phone keeps the audio on disk.
No timer forces an upload. Auto-Sync, manual retries and daily coverage recovery
all respect the daily deadline, permanent parks and account limits.
The switch `mobile-wal-temporary-503-retry-off=true` restores the earlier rule,
where a 503 after 72 hours parked the file unless it was `record_capture_pending`
with `X-Omi-Record-Retry: missing-jobs-v1`. `Recording Upload Held` counts files by
`hold` (`parked` or `daily_retry`) and `reason`.
On either upload route, only a 409 with a top-level `record_capture_privacy_blocked`
or `sync_batch_privacy_blocked` and `X-Omi-Sync-Disabled: account` can mark an account
opt-out. The phone retains the park plus a separate fingerprint of the owner, file
name and contents, conversation and session. Missing identities stay parked.
After the server confirms cloud sync is on, the normal transfer gate can check
`POST /v2/sync-local-files/privacy-check` with just `conversation_id` and
`recording_session_id`. Only a 200 with `{"allowed":true}` for the same account,
target and files permits the ordinary upload. The check never acknowledges audio.
Failed probes defer another metadata check for at least 15 minutes. A later
recording conflict sets a daily deadline for the check. It never grants permission
to send a file. A kept-on-device answer also leaves the park intact.
The first refusal binds the hold to the digest of the completed upload stream.
The digest is computed from the exact chunks sent, never the path, and only when
such a refusal or a `bp_wh_` receipt arrives. The park is stored before that hash starts,
already marked as a known refusal, and the proof is added after it. A failed hash
leaves a park with no retry, never one the phone asks about as unexplained. An
incomplete read grants no retry. After the account check, the phone verifies
a snapshot of the whole batch and uses it for receipt fallback and authentication
replays. A batch over 16 MiB stays parked. If the path has changed when the
response arrives, that response cannot retire the replacement file.

A park, an opt-out and a daily deadline are on disk before the call that set them
returns. Ordinary transient waits may share one write per ten seconds: a process
death can cost one early repeat request, never a park. An unwritten wait is dropped
at sign-out or an account change, never written late over that account's row.

Sign-out saves only hashed keys, fingerprints and integer wait values for parked
files. A new login must reconfirm the cloud setting. Returning to the same account
does not revalidate work queued by the old login. A clock correction cannot erase
a park. Older clients can read the original signed-in V2 rows but cannot restore
the anonymized rows retained at sign-out.

Daily coverage recovery can bypass ordinary transient waits. A compatible server can include an exact-bundle
coverage ticket. The phone checkpoints the first wait and next due time per
account and sealed filename and digest. On the next due pass it sends a
metadata-only PUT when the bundle still matches, and defers the multipart
upload only if the server confirms the coverage memo. Ticket expiry, renewal,
or rebundling does not change the first wait.

After 24 hours of coverage waits or capture day 28, whichever comes first,
the phone isolates the file and checkpoints one recovery attempt per day.
The server issues a metadata grant only after it has observed a coverage wait
for the same account, device, target and exact file and the earlier of those
two deadlines has passed. A missing grant allows a normal daily upload so
coverage can be observed again. A grant permits one exact-file upload through
current custody admission. A merged donor may explicitly retain the file
locally. A storage integrity refusal keeps the file eligible for daily retry. A queued receipt still leaves the local copy in place while the
job is processing. Unresolved coverage waits stay out of both individual
and bulk lookback retirement, including when Release disables new grants.
The coverage waits live in `WalCoverageFileStore`: a JSON base plus an append-only NDJSON delta log,
replayed and compacted on load and after 256 appended lines; it changes storage, never a wait's rules.

Each recording remembers that the server's last answer was the record wait
(`Wal.recordWaitCopy`, saved as `record_wait_copy`) and counts the answers in a
row that carried the server's longest hint (`Wal.recordWaitLongAnswers`, saved
as `record_wait_long_answers`). The server asks for its longest wait, 30
minutes, only for bytes it has already compared. From the fourth answer in a
row that carries that hint, the automatic drain leaves the recording out for
six hours (`record_wait_until`) instead of posting the same file again every
half hour. A shorter hint ends the hold and starts the count again; any other
server answer, an acceptance or a status change clears all three. A deliberate
single-recording upload and the daily recovery attempt are not held. The file, its row and its retention are untouched: this state
only paces re-posts and tells display that the recording is a backup copy
being checked (`walIsConversationCopy`), not audio waiting its turn.

HTTP 400/413 is feedback for Omi, not a per-recording user repair. The ledger
stores only a closed reason token, HTTP status, first refusal time and last
attempt time. Daily attempts stop seven days after the first refusal, except
`invalid_capture_time`: that reason retries daily during the first week, then
no more than once every seven days indefinitely until accepted. A weekly probe
bounds recurring full-file traffic while allowing a later server rollout to
recover retained audio: at most five full-file probes per rolling 30 days after
the first week (roughly 4–5 times the file size, plus request overhead). Other
reasons keep their existing expiry. Audio and both stored clocks stay intact; after seven days the aggregate still counts the row
as reported. Restart and connectivity wakes respect the same persisted last
attempt. Legacy refused rows start their window at the first recovery attempt.
Each attempt uses one file, under the existing 25-refusal-per-drain cap. Valid
audio keeps priority, with a separate unknown-clock batch after at most 36 valid
batch attempts. This shared budget is checkpointed on waiting WALs in the same owner
index before each valid attempt and resets after an unknown batch enters the
gate, so restarts cannot erase it and unknown backlog cannot monopolize uploads.
Local-only and held custody stay closed to automatic uploads, including refusal
recovery. A held recording may retry a recoverable refusal through Home's
explicit Process now action; the hold and stored clocks stay intact. Deterministic
`too_large`/`too_many_parts` refusals retain their existing no-retry guards.
No install migration, clock reset, or receipt is needed: an unheld old
invalid-date refusal automatically becomes eligible on its next weekly due date.
`OMI_INVALID_CAPTURE_TIME_RECOVERY_OFF=true` restores the seven-day expiry for
this reason without changing any stored state (compile-time, default false).

A framed file of at most four bytes has no audio payload and completes as a
no-op. Larger files, including tiny compressed speech, always retain normal
server decoding/VAD. Refusals emit the registered `WAL Upload Refused` event with
bounded reason and status. `SyncProvider.refusalSummary` exposes count, seconds,
reported count and `userActionCanHelp=false`; refused rows do not enter user
attention or offer Retry. Original audio remains in the full inventory.

The Catching up dates cover the latest contiguous pending run on one local day.
Old uploaded handles contribute dates only after a recent authoritative pending
reply. A proved completion acknowledges custody. Confirmed absence requeues intact audio
through the existing deduplicated upload path. Missing/transient reads alone do
not imply success or renew a pending span. All backlog counts remain available.

Guard: `test/unit/sync_attention_policy_test.dart` and
`test/providers/sync_provider_needs_attention_retry_test.dart`.

Status words follow one derivation, `AudioPipelineStatus` (`lib/utils/sync/audio_pipeline_status.dart`,
ruling David 2026-11-29). "Catching up" shows only while audio moves from the pendant to the phone
(`SyncProvider.isPendantTransferActive`). Phone uploads are a plain status ("{d} uploading"), or,
while `UploadHealth` reports failing (three server or transport failures spanning ten minutes, or
any 401/403), "Not uploading · safe on this phone" and "Uploads aren't going through". Pacing waits,
429 and per-recording refusals never count as failing. Backup copies of saved conversations,
server processing, confirmed/retained audio, on-device and Transcribe Later queues never enter
these figures. `UploadHealth` is display only: it never changes retries, custody or deletion.
Guard: `test/unit/audio_pipeline_status_test.dart`, `test/unit/upload_health_test.dart`.

Backup copies are internal custody, never user work (ruling David 2026-12-14, superseding the
2026-11-29 clause that kept "All recordings synced" back while backup copies remained). A backup
copy is a cloud copy being checked (`walIsConversationCopy`: linked to a saved conversation or held
by `record_capture_pending`) or a phone-only copy linked to one (`WalProcessing.phoneBackup`). When
on the pendant, waiting to upload, transcribing and untranscribed phone-only audio are all zero,
Offline Sync and On the Way show the synced state even with backup copies on disk; neither lists
them as pending. Sync details shows only Your Omi, On your Omi, Waiting to upload, Transcribing and,
when untranscribed phone-only audio exists, On-device only (never `phoneBackup`); backup-copy
duration goes only into "Copy details for support". Display only: disk custody, retention,
deletion, `WalProcessing`, upload eligibility and the record-wait pacing above are unchanged, and
backup copies still upload. Guard: `test/widgets/sync_display_truth_render_test.dart`.

## Offline Sync cleanup acceptance (#24783)

- [x] Saved Custom STT coverage uses the recorded session mode, independent of later preferences.
- [x] Covered phone copies enter synced retention; partial, held, on-device and unlinked audio remains recoverable.
- [x] Targeted/grouped and bulk cleanup check selected identities, report retained/unconfirmed entries, and refresh after partial failure.
- [x] Unsupported pending flash-page cleanup retains the row and reports failure; processed-page ACK errors propagate.
- [x] Legacy positional indexes are invalidated after attempted deletion without treating a rejected command as success.
- [x] Regression coverage: `capture_transcript_coverage_test`, `l5_capture_committed_test`, `offline_sync_recording_blocks_test`, and device deletion protocol suites.
- [ ] App release containing the verified fix (tracked separately from source merge).

## Reauthentication recovery (#24777)

The ledger outlives the authentication screen. After Home mounts for an authenticated
session, its explicit local-recordings refresh scans native migration receipts, then
reconciles active, parked and retired inventory for that owner. Only afterward does
Offline Sync refresh its view. Ordinary inventory reads never restore retired rows:
sign-out clears providers before clearing the old UID, so read-time restoration can
republish the retiring account. Refresh work captures the session generation and UID
before awaiting disk access; a successor session cannot adopt that work.

Existing batch rows resolve their legacy/Watch owner before admission. Ambiguous
ownership remains parked with the source audio and migration evidence intact. The
legacy job receipt and quarantine preference survive sign-out; a migrated uploaded
row retains its job ID and hold so the shared reconciler delivers its result without
another upload. Recovery does not change automatic-upload or local-only choices.

- [x] Same-owner cold start and in-session reauthentication restore parked inventory.
- [x] Foreign accounts and unresolved batch ownership remain hidden and recoverable.
- [x] Accepted legacy jobs survive preference clearing and resume as processing.
- [x] Regression suites exercise real WAL persistence, retained bytes and repeated intake.
- [x] Native iOS simulator persistence/reauthentication verification with disposable PCM audio, real preferences and index.
- [ ] Store release and original-customer recording recovery, tracked separately from source verification.

## End-of-recording marker

`CaptureEndDetector` (`app/lib/services/capture/capture_end.dart`) keeps the last time the on-phone VAD heard
speech and reports an end on an explicit stop (`user_initiated`), a lost or removed pendant (`disconnect`), or
when the server-provided silence timer runs out (`silence_backstop`). `CaptureEndReporter` posts it to
`/v2/sync-capture-end` and again when the recording's last sealed file is accepted, so the final copy says no
file is pending. The reporter is an observer: audio up to the end that is still being written or published counts as
pending (`MobileBatchBuffer.pendingJournalCount`), so it waits for the capture lifecycle and never drives it.
This observer reads retained journals from disk, including failed append/seal/publish operations and prior
processes. Losing a writer or replaying a journal cannot erase pending evidence. A retained journal stops
counting only when the ledger reports server acceptance for that file and the current byte length matches
the accepted length; an accepted prefix cannot hide later appends. Unreadable metadata over-counts; an
unreadable directory omits the marker. The index separately counts every unproven row, including transport-only
`synced` copies and terminal refusals. Counts may overlap while registering/replaying; only delay is allowed.
An observation is bound to its account and WAL generation before queuing and rechecked after disk reads:
logout cannot turn an emptied active index into an old recording's zero. This adds no startup index save.
A process-wide append revision also invalidates an observation if capture writes during its asynchronous
disk read; the end stays queued for a later accepted-file wake. Retained torn originals remain pending.
The marker is latency information only. It never seals, uploads, deletes or releases a WAL,
and no custody rule above reads it: a marker that is lost, refused or switched off (PostHog
`upload_end_marker_off`) leaves the server's ordinary wait in place. It is held in memory, so an app killed
before the resend simply takes that wait.

## Standard mobile batch live-ring proof

Automatic Standard batch retains the original BLE header and device at its
routing boundary. Only a complete accepted append observes the shared live
packet counter; a refusal falls through untouched to ordinary capture. A file
never spans two ring incarnations or live sessions. Missing, reordered and
fragmented packets keep the existing fail-closed behavior.

`batch_live_session` is a unique session identity, not a persisted integer BLE
epoch. `live_device_id`, `live_ring_id` and the contiguous live ordinal interval
bind its phone samples to the pendant. At each existing one-second audio fsync,
the journal atomically checkpoints that exact prefix. Seal fsyncs and checkpoints
before publishing. Replay parses and fsyncs complete bytes, preserves at most the
checkpointed ordinal prefix, and persists the recovered WAL index before it can
publish custody. Bytes after the checkpoint remain recoverable without invented
ordinals; a short or inconsistent prefix loses its proof.

Validated mark boundaries are persisted separately as mapping evidence under the
original session identity. They carry no reclaim authority by themselves. The
same mark-pair/contiguous-union implementation combines them with exact indexed
WAL references, including ordinary fallback chunks. Reconnect can complete an
old session proof only against the same ring incarnation, existing phone bytes
and persisted index; old ordinals never enter the new session's tracker. The
custody validator reads the index without journal discovery. Owner/generation
checks still fence publication and commands, and an unproven oldest prefix still
blocks every newer range.

Default-on kill switch: build with `--dart-define=OMI_BATCH_RING_PROOF_OFF=true`
to retain today's batch behavior: no batch counter observation, live metadata,
mapping restoration or new reclaim proof. Audio, upload choice, retry caps,
legacy firmware, Custom STT routing and ordinary live custody are unchanged.
Regression guard: `test/services/wals/batch_ring_proof_test.dart` (also executed
with the real compile-time switch off).

## Orphan audio recovery (stage 1, INV-CAP-1)

Stage 1 never deletes or rewrites audio or sidecars. Its adoption proof does not
license deletion: a local ring receipt, empty index or transport label cannot
supply server confirmation. The separate [stranded-orphan reclaim](#stranded-orphan-reclaim)
exception applies only to complete-census, entirely unreferenced audio with both
clocks older than 67 days (`orphanReclaimAgeSeconds`), under David’s explicit ruling.

The ledger's explicit foreground resume/15-minute recovery pass runs only after
startup admission finishes; headless workers skip it. While live audio is arriving
(a frame in the last minute) the pass runs at most every two hours instead, because
its census visits every Documents file (`orphanRecoveryDue`); it
still runs, and the delay only defers adoption, never audio retention. The shared read-only
inventory census runs outside the capture queue and includes active, retired,
foreign, `wal_index.sqlite` rows and checkpoints, main, backup, temporary and quarantined rows, batch journals, native
owner receipts, `.wal-live-receipts` sidecars, legacy jobs/preferences, ring
checkpoint/download refs and capture-committed journals (including temporary
files). A sidecar reserves only its managed basename; missing or unreadable
sidecars leave that audio visible as receiptless, never eligible for adoption
or reclaim. Receiptless live writes, including ownerless capture and the
receipt-issuance kill switch, also use managed basenames. If index publication
is interrupted, a later account therefore cannot adopt those bytes through
legacy filename heuristics; the census retains them as aggregate-only managed
audio. The directory scan examines at most 128 ordinary entries, skips
`staging` and `retired` before the budget, and reports truncation separately.
Unscanned managed names remain receiptless. Unexpected or invalid sidecar
entries are diagnostic and do not invalidate unrelated census results; a sidecar
reserves its basename only after validation and an unchanged-file check.
Receipt publication syncs its containing directories before audio bytes are
written; every audio file is flushed before index admission, and receiptless
audio also syncs the documents directory. A failed barrier leaves that WAL in
memory and emits `WAL Write Receipt` with `directory_sync_failed`. If a
receiptless audio write completed but its directory barrier failed, the file is
removed and the WAL remains unindexed: without a durable owner-bound receipt,
that file cannot be safely retained or admitted. Storage-blocked pendant intake
is bounded at 2,000 buffered frames and reports subsequent drops. After three
consecutive native directory-sync failures, the process opens a fail-fast
circuit. Later custody writes stay in memory while native barrier probes retry
with exponential backoff from 30 seconds up to 30 minutes; disk admission
resumes only after a probe succeeds. Native directory sync runs off the UI
thread. Receiptless retries probe the open directory circuit before creating
audio, keeping the WAL in memory if that probe fails. A receipt remains until
both restart-index files have been flushed and
their shared Documents directory has crossed the native durability barrier;
failure retains replay proof for the next startup and emits the generation-
fenced `directory_sync_failed` receipt event. When pending receipts
exist, deleted-account cleanup captures persisted main, backup, temporary and
quarantine index references before account-purge index rewrites, then reuses
that snapshot after WAL readiness. It reads at most 128 receipt entries per
batch and releases the index-writer lock between batches. Pages refresh the
snapshot under the lock only after an index revision change, retaining earlier
references across refreshes; incomplete reference checks retain the audio and
are reported. Empty receipt directories do not trigger an index-reference scan.

A listed deleted account can be restored: on this phone, on another one or by support. So a listed
account that signs in again keeps its recordings at launch (`readErasableAccountUids`), also after a
sign-out (`returnedAccountUids`), and the server's deletion status settles it (`settleDeletedAccount`,
whenever `AuthenticationProvider` reads the status: at launch, or later when the launch got no answer, at
sign-in and after a restore):

| Server's answer | What the phone does |
|---|---|
| Active: no deletion, or a cancelled one | Takes the account off the list and ends the in-memory fences |
| The deletion stands | Erases the account's audio, as at launch for an account that is not signed in |
| `billing_failed`: the account works, and its deletion may still finish | The recordings and the list stay. An erase that failed earlier is not finished any more |
| No answer, an older server, or a value the app does not know | Nothing. The recordings and the list stay |

An erase that this phone began and did not finish is finished at the next launch
(`unfinishedAccountDeletionUid`): after a deletion on this phone, and after the server said that the deletion
stands. It ends when the server says that the account works (active or `billing_failed`). An answer the app only
assumed offline is kept until the status is read again. A listed account that came back and signs out, or whose
session ends, before a clear answer keeps its recordings until it signs in again and the server answers, or until
it is deleted on this phone again. Guard:
`test/services/wals/restored_account_recordings_test.dart`.

Unreadable, invalid, changed or unresolved index, journal, preference or consent
sources prevent adoption. Wrong-typed or quarantined
legacy preference inputs also make the census incomplete; recovery and support
export share one raw, read-only preference snapshot. That snapshot is compared
again at admission. Consent reads never repair unknown types to cloud defaults:
non-string STT settings, wrong-typed policy booleans and archived consent preserve
a hold. Ring checkpoints must match the known version and full range/reference
schema, including batch-session chunks and download receipts; unknown keys,
versions or skipped malformed entries block certainty. Ring receipts reserve
local files; capture receipts are read for owner history, never inferred as a
file-bound server receipt for a rowless orphan.

The local-only classifier assigns working (`.part`, `.torn`, `omibatch*`,
`omimobilebatch*`), receiptless_managed, unparseable, owner_unknown, expired or
recoverable. Receiptless managed audio is retained and excluded from recovery
and reclaim. A complete
mono filename and strict complete length-prefixed frames establish capture time
and duration. Automatic recovery requires a plausible capture time within 58
days (`orphanRecoveryWindowSeconds`), leaving two days inside the server's 60-day
production admission window (`serverSyncLookbackSeconds`, mirroring
`SYNC_BACKFILL_MAX_AGE_SECONDS` since #25677). A dev build against a 30-day dev
server adopts 30–58-day orphans that the server then refuses; the row stays held
as `outsideRecoveryWindow` and its audio is retained, so that mismatch only costs
a refused request. One such refusal also retires every waiting row with an equal or
earlier real start time. Rows dated before 2024 (0 = unknown) only look old (VP-04): the
server refuses 0 as `invalid_capture_time` and reads the other times as now. A refused request that holds one is sent
again file by file. If the server refuses such a file on its own, it refused the clock:
the file goes on the `invalid_capture_time` retry (daily for a week, then weekly) and
sorts behind all dated audio. Older audio
stays on disk. A different account's owner in any custody source prevents
single-owner proof; at least one index/memory row must prove the current owner.
Rows with no recorded account (unstamped or the anonymous `legacy` marker,
including legacy pending-file/job preferences and ownerless ring refs) are no
evidence either way and do not block adoption (David, 2026-12-09, SCA-7373).
A phone whose earlier account left only ownerless traces therefore adopts that
audio into the signed-in account; this risk is accepted.
A capture journal's owner hash must match the current UID. No inference from
filenames or the currently signed-in account overrides historical ownership.

David's superseding ruling (2026-11-17): recovered rows enter plain `miss`
for automatic upload only with single-owner proof, no `onDeviceOnly` or
`holdForUser` row in any current, backup, temporary or quarantined generation
or live/retired/foreign memory bucket, and an account preference permitting cloud
upload. Otherwise `holdForUser=true`. An unavailable history snapshot fails closed to a hold. Optional legacy WAL
policy fields retain the same false defaults as `Wal.fromJson`; a missing/null
optional flag does not assert local-only history. Present non-null invalid flag
types are treated conservatively as local-only. Unknown storage enums, malformed file-path types and disk rows without a nonempty path make the census incomplete; they cannot erase a possible reference. Offline auto-sync off, any durable Custom STT choice (including the pinned
on-device choice), malformed/unknown STT settings, keep-everything-on-device, save-live-hours, active
on-device overflow or the selected local capture route all preserve the hold.
The raw Custom STT document must match the current serialized schema, including
nullable text, port, transport, string maps and response schema fields. Unknown
keys, wrong types or invalid structured values hold even when provider is Omi
and send-raw is true; no coercing parser can silently manufacture cloud consent.
Preferences, memory policy and the kill switch are checked again after budget I/O at admission.
The ruling is recorded in the lane evidence `ruling-2026-11-17-orphans.md`. The hold also overrides the daily
`uploadRejected` retry lane after a refused manual request; a refusal cannot
create automatic consent. `holdForUser` (rather than
`onDeviceOnly`, which blocks `syncWal` even for an explicit action) is the
existing user-controlled path: `LocalRecordingsProvider` lists held rows in
Home, `RecordingListItem` opens the recording sheet, and its Process now and
confirmed Delete actions call the provider's `upload`/`delete`. No new UI is
needed. New recovered rows persist `recovered_orphan=true`; their WAL id is a
stable hash of the original basename, keeping same-second/fractional/collision
files separate in playback/share caches and upload attempts. Source filenames,
device and capture time stay intact. Existing rows retain their legacy ids. Recovery publishes `heldRevision` after its batched save so an open
recordings view refreshes. Manual upload uses the existing ledger/uploader;
if the server rejects a later attempt past its lookback, the existing
`outsideRecoveryWindow` status is persisted, the held row stays visible as
failed, and every audio byte remains retained until explicit user deletion.

At most 200 oldest eligible files enter `miss` custody per pass, at most 400 per
rolling 24 hours, and rows this phone may still upload (`inProgress`, `miss`,
`uploadRejected`) across all buckets never rise above 720. `uploaded` rows do not
count: the server already holds their bytes and owes only a verdict, and a server
processing backlog must not stop adoption while orphans age out. Terminal rows
(`corrupted`, `outsideRecoveryWindow`, `unsupportedAudio`) never upload again and
do not count either, nor do `onDeviceOnly` or `holdForUser` rows: they move only
on an explicit user action, and thousands of phone backups starved adoption.
Timestamped reservations fsync to a device-local budget file before row admission. Each pass then
settles its reservation to the rows it returned, so a pass stopped by a new file, a background
transition or a skipped file costs nothing for audio that did not return. Only a crash or an
unsuccessful save may spend budget without adoption, because rows may already be on disk. A missing budget is
created by rename. An empty, torn or invalid one is replaced the same way and counts as fully spent for every
account on the phone, so adoption resumes a day later. An entry dated ahead of the clock blocks adoption and is
never rewritten; logout cannot clear this budget with account preferences. Each nonempty pass
makes one index save. Generation, foreground, admission, kill switch, references,
source metadata, file size and mtime/ctime are rechecked before committing rows.
An unsuccessful save rolls back unpublished rows by object identity within the
same session; a later pass can retry them. The daily reservation remains spent,
and audio remains untouched. Only successful publication advances `heldRevision`.
Configured directories outside Documents are classified but retained in place,
and excluded before reserving pass/daily budget so they cannot starve eligible
Documents files.
No census or audio decoding runs inside the capture queue. The first census
validates every file's framing; later foreground passes reuse a process-local
positive frame-count cache only when path, size, mtime and ctime are unchanged.
Zero/failed reads are never cached, so transient I/O failure can recover on a
later pass; malformed files are conservatively re-read. Every pass
still performs the full reference/ownership/stat census and recomputes age and
classification. Known Limitless random/sequence, collision and estimated-clock
filename suffixes are parsed without changing the source name; the recovered
row preserves `clockRun`. The server's supported trailing `_uN` collision form
is accepted; a nonce between `clke` and timestamp stays unparseable/retained
because uploading that original name would lose its clock partition.
Age is read again immediately before each admission,
after budget I/O, and a capture outside the current 28-day window is retained.
This cache is derived data, never custody/deletion proof; only
entries in the latest orphan corpus survive, and stop/account reset clears it.
Diagnostics count actual frame-reader calls and cache hits.
Support exports reuse the opaque ledger framing snapshot when available, while
still refreshing reference, owner, stat and age evidence. Only aggregate results
are serialized; the cache never enters diagnostics or telemetry.
Cold scans after a restart still read the corpus; no device-scale timing or memory claim is made. Commit metadata
checks are bounded to 512 other sources plus the 128-entry receipt budget (640
total) and five directories; larger source sets retain everything for a later
supported pass. The automatic drain excludes
held pending rows; a clean-phone plain `miss` follows the existing automatic
drain. Normal server confirmation and retention govern uploaded copies.

Recovery starts only after the server allows it: `orphan_audio_recovery_on` must
read true and the kill switch `orphan_audio_recovery_off` must not. Flags not
loaded, a failed request, a missing key or an error keep recovery off, and a pass
that is off reads no recording, writes no row and leaves the budget file alone.
Reclaim keeps its own switch. Adoption preserves
all bytes, a foreign-account trace retains, local-only history/choices preserve a
hold, and held rows cannot automatically upload. Local caps bound the backlog;
existing server backfill pacing bounds processed-speech cost. This stage makes no storage
reclamation or duplicate-processing outcome claim. `Orphan Audio Recovery` is
one typed aggregate event per pass: class/age counts and bytes, adopted count,
cap/change/reference, commit-time expiry and outside-Documents skips, and a bounded fence result. The diagnostics export's
`local_recording_inventory.orphan_classification` uses the same summary and
never exports paths, basenames, account IDs or per-file entries.
`Orphan Audio Receiptless Custody` separately aggregates receiptless managed
count/bytes, managed-receipt-missing skips, phase, scan truncation and census
completeness for recovery and reclaim; receiptless files count as managed-receipt
skips in both phases and are excluded from age buckets because their capture
metadata is not trusted. It exports no paths, basenames or owners.

Guard: `test/unit/wal_orphan_recovery_test.dart`; startup admission's existing
no-orphan-discovery contract remains separately guarded by
`test/unit/wal_startup_admission_test.dart`.

Consent/custody preference quarantine is an observation of the current store,
not a permanent historical marker: the shared preference-quarantine subsystem
prunes archives after seven days. While an archive exists, it holds consent or
invalidates reference completeness. After pruning, the defined current setting
defaults apply; this pass adds no durable unknown-consent marker. Indexed local-only
or held rows still preserve phone-wide history regardless of preference pruning.

Unreadable index quarantine is custody evidence, not disposable diagnostics.
It intentionally prevents adoption until repaired; do not prune it merely to
make a census complete. More than 640 sources or five directories defers the
bounded commit.
Files classified `owner_unknown` are retained, not assigned to the current account or
surfaced as its held rows; `owner_unknown` remains an aggregate diagnostic.
Save All, the phone's one audio export, also saves them as WAV files (David's 2026-12-08
decision for REQ-004, SCA-8066), and so it does `expired` files: no row lists them and recovery
no longer adopts them, so the export is their only way off the phone. `recoverable` files are left
to recovery. `orphan_audio_export.dart` takes its own read-only census:
it adopts nothing, spends no recovery budget, writes no dry-run report, reclaim journal or
frame cache, and the files stay where they are with their custody unchanged. Audio only a
quarantined index lists is exported unless that index names another account for it. Only a
quarantined row naming the signed-in account proves a file is theirs; every other exported
file (`owner_unknown`, `expired`, unadopted batch, unowned quarantined row) may be another account's, so
Save All asks once, with their count, before building any WAV, and Cancel saves nothing.

## Stranded orphan reclaim

David's 2026-11-17 ruling item 2 (recorded in chat in
`omi-workspace/data/run-2026-11-17-pendant-diag/ruling-2026-11-17-orphans.md`)
is the authority for the [INV-CAP-1 exception](../../../../product/invariants/pendant-audio-retention.md#explicit-exception-stranded-orphan-audio-older-than-67-days).
Only `LocalWalSyncImpl`'s `wal_orphan_reclaim.dart` may apply it, foreground-only,
after admission. Existing paced recovery wakes invoke reclaim after recovery settles;
there is no startup census, separate timer, uploader or UI.

A complete #25573 census reserves every file named by every current/backup/tmp/quarantined
index generation, live/retired/foreign/held memory row, live receipt sidecar, ring
checkpoint/download receipt, batch journal, native owner receipt and legacy file/job
preference. Every owner in `wal_index.sqlite` and its pendant checkpoints counts. The legacy
`omi-pendant-v1.sqlite` stores active and stored packets inline, with no external file references.
Neither database nor its companion files can be candidates. Working `.part`,
`.torn`, `omibatch`, `omilocked` and `omimobilebatch` files stay intact. The filename capture time
and mtime must both be strictly older than 67 days: the 60-day server lookback plus the
7-day `margin_days` of `backend/deploy/storage-lifecycle/retention_contract.json`, so reclaim
never deletes audio the server would still admit or recovery could still adopt. All three
ages derive from `serverSyncLookbackSeconds` in `orphan_audio_classifier.dart`, and a test
fails if the reclaim age is not strictly beyond the recovery window plus that margin. The
2026-11-17 ruling set 45 days on a 30-day lookback; David's 2026-11-18 decision (item 2,
`omi-workspace/data/run-2026-11-18-support-packet/decisions.md`) replaces that premise.
Ambiguous clocks and files outside
Documents stay intact. The deletion predicate is independent of single-owner adoption
proof: multiple accounts do not prohibit reclaim, but any account's reference does.

The census waits for a directory stamp older than a coarse clock tick before listing it.
A changing directory defers the pass. The scan runs off the capture queue. A pass considers
at most 2,000 candidates in 25-file turns with a 16 ms yield off the queue. After a capped
pass the existing foreground wake can start a fresh census after a minute of idle time.
A source change aborts the rest of the pass. Each turn checks session
UID/generation, admission, headless/foreground state, raw legacy preferences, every
source/directory stamp, fresh memory references and file type/size/mtime/ctime.
Legacy pending-file basenames remain reserved across directory/container aliases,
so path-string differences cannot grant deletion. More
than 640 sources/five directories defers. Sources remain immutable; only the Documents
directory stamp is advanced synchronously after our own unlinks. One batch intent is flushed asynchronously before entering the capture queue;
a fresh final revalidation has no await through unlink. Completion
is flushed asynchronously after leaving the queue.

Device-local `Documents/orphan_audio_reclaim/tombstones.json` is a flushed, atomically
replaced ring of the latest 200 attempts (hashed local file/stamp key, bytes, mtime,
attempt time and pending/completed state). It survives account changes and is never
exported. A non-blocking advisory OS lock serializes cooperating processes; the foreground
singleton coalesces calls and headless engines skip reclaim. OS locks do not
serialize isolates in the same process; malformed/oversized
journals stop the pass. Capture-committed lists use the canonical receipt parser
and reject malformed rows or unknown fields before the census can be complete. An interrupted temp never grants permission. Intent is
persisted before either unlink; sidecar is removed before audio, so an interruption
after audio unlink leaves no geolocation sidecar. A pending entry does not authorize
replay: a fresh census and unchanged-file fences are always required. Repeating the
same identity replaces its attempt; absent files do nothing. Completed history ages
out by the 200-attempt bound; uninstall removes the device-local journal.

`orphan_audio_reclaim_off` follows the destructive Watch kill-switch pattern: only
resolved false permits deletion; true, unknown and unreadable retain. It initially
retains until the mobile custody lead enables David's device, then the fleet by
2026-11-24 (within one week). Expand only if census unreferenced count falls by exactly
the deleted count and missing-recording reports do not rise. Setting true stops new
reclaim; deleted bytes cannot be restored. This PR does not create or enable the flag.

`Orphan Audio Reclaim` emits aggregate files/bytes deleted, bounded skip reasons and
pass result; no filenames, paths, owners or tombstones. The account-deletion
`wal_orphan_purge` event sets `reference_scan_incomplete` when a bounded index scan
or purge-snapshot refresh cannot establish complete references, while retaining
uncertain audio. Missing events are unknown,
not zero deletions. Device timing, actual reclaimed space and ramp outcomes require
physical-device acceptance. Guard: `test/unit/wal_orphan_reclaim_test.dart`.


## Changing transcription modes

The preference chooses a provider for future frames. The allowance describes
what the account can use. Neither changes the custody of existing audio.
`wal_processing.dart` derives each row's next step from its existing ledger
fields. Upload, local processing and manual review take separate decisions.
The derived state never grants retention or deletion authority.

| Original audio | Automatic work | Cloud handoff |
| --- | --- | --- |
| Phone capture without a result | Local runner with overflow enabled | Pick recordings in On-device recordings, then confirm the selected duration |
| Live copy linked to a conversation | Wait for exact transcript coverage | Excluded from review and repeat recognition |
| Drained device audio | Local runner with drain-time consent | Confirmed pendant Sync, or picked like phone capture |
| Kept for allowance | Local runner | Use This Month's Minutes |
| User hold, prepared transcript, local result, server receipt | Existing hold, recovery or receipt owner | Excluded from review |

At a local/cloud preference boundary, capture seals the current cut and waits
for its bytes and index before saving the choice. On failure the old choice
remains. Frames admitted during the write retain the previous route. The first
frame with a different route splits that tail synchronously. The usual crash
window for frames still in memory remains. An old socket cannot take new-route
frames even if the settings notification runs late.

Nothing is preselected and nothing moves on a mode switch. The user picks
recordings one by one; a sibling in the same recording session with transcription
evidence excludes only recordings whose own time overlaps it (unknown time fails
closed), since a job covers only the time it recorded.
Review takes a single-use snapshot of exactly the picked rows, bound to the ledger, account, generation,
route revision and recording identities. New arrivals are excluded. Confirmation
rechecks the files, claims, consent and evidence before modifying any row. The
existing index stores the authorized change to `onDeviceOnly`, preserving
`capturedOnDeviceOnly`. The automatic uploader and runner cannot claim a row
during that save. A failed write restores phone-only custody. A durable success
uses the existing coordinator and upload identity, including after restart.
Aggregate diagnostics distinguish phone work from an empty upload queue.

Run `flutter test test/unit/wal_processing_test.dart test/unit/phone_recording_review_test.dart
test/unit/local_wal_durability_seam_test.dart test/providers/sync_provider_needs_attention_retry_test.dart`
from the app directory for the state matrix, review races, disk cuts and a
real provider-to-ledger upload with synthetic transport.

## Drained pendant audio under on-device transcription (SCA-5264)

Ruling David 2026-11-27 (anx `ev-87eac038a79c0e03e470`). With on-device STT selected
(`SharedPreferencesUtil().onDeviceSttSelected`: custom provider `onDeviceWhisper` only), the ring
drain runs as it does in cloud mode, and each chunk is persisted phone-only at persist time
(`onDeviceOnly` plus `capturedOnDeviceOnly`, so `repairLegacyImportedCustody` keeps it), decided by
`DrainedAudioCustody.phoneOnlyAtPersist`. Automatic upload stays off for every custom provider. A
later mode switch never rewrites custody.

- The on-device runner transcribes these chunks newest first, while the app is open (above the
  battery floor) or on a charger. Choosing on-device STT is the consent; the overflow setting and
  `shouldKeepAudioLocal` are unchanged. Contiguous 60 s chunks from one device (gaps up to 2 min,
  spans up to 1 h, `groupOnDeviceWork`) are one conversation and one `from-segments` upload. A 429
  pauses the runner until Retry-After (1 min to 1 h); the audio stays put.
- Rule 2 (release only on confirmation): after `from-segments` succeeds and the conversation reads
  back by id, `persistOnDeviceConversation(serverConfirmed: true)` writes the conversation and moves
  every chunk of the group to `synced` with `syncedAt` in one save, so a crash never strands audio
  outside retention or splits a group. Only the existing synced-copy retention deletes the bytes.
  Keep-everything-on-device never posts, so it never releases.
- A manual Sync the user confirmed (after the custom-STT and SD-card warnings) calls
  `SyncProvider.syncWalsAfterConfirmation`. Whatever mode is selected now, it returns drained device
  audio that is still waiting (no on-device conversation, no prepared upload, not claimed by the
  runner) to the ordinary upload path, and for 15 minutes chunks drained by that Sync are persisted
  uploadable for the same account and provider revision. A cancelled warning releases nothing. Phone-captured on-device audio is never
  released there.
- The runner claims the WALs it is transcribing (`claimForOnDevice`), and re-checks custody before
  posting, so a manual Sync and the runner never both process the same audio.
- Drained chunks keep their drain-time consent: after a switch back to cloud STT the runner still
  transcribes them on the phone (a confirmed manual Sync sends them to the cloud instead). Phone
  overflow audio still needs the overflow setting.
- A group whose own audio cannot be transcribed (no speech, unreadable or missing bytes) waits
  30 min, doubling to a day, and never blocks other groups; its audio stays untouched. A chunk with
  an unknown device clock (`timerStart` 0) is always its own conversation.
- The same wait applies when repeating an upload cannot succeed: a 422, a 404 when an accepted
  conversation is read back, or one recording over 500 segments. Other server and network errors end
  the run, and a Retry-After on a 429 or 503 pauses the runner.
- The decoded transcript is saved in the recording's index row (`on_device_transcript`) before the
  upload and reused by every retry. It leaves with the row, at sign-out, when the conversation is
  saved, or when the recording returns to the cloud path. A refused recording, and an accepted upload that could
  not be read back, also pin their `client_session_id` there, so audio drained later starts its own
  conversation.
- `from-segments` answers `deleted` when the user deleted that conversation. The recording is then
  finished (`synced`, `on_device_upload_failure: conversation_deleted`): nothing is fetched, shown or
  uploaded again, and server-held audio for it is cancelled. The file stays until the user removes it,
  because the server never confirmed its audio.
- `mobile-on-device-queue-isolation-disabled` restores the older queue (every upload failure ends the
  run, each try decodes again). Guard: `unit/on_device_queue_isolation_test.dart`.
- The runner kill switch (`mobile-on-device-runner-disabled`) is checked on every run, in the app
  and in the Android background worker. Killed, nothing is transcribed, the controller and native
  overflow configuration turn off, and custody is unchanged.
- Scope: the drain runs on ring-buffer firmware (3.0.20+). Multi-file firmware keeps today's
  behaviour under any custom STT.
- Other custom providers keep today's behaviour: no automatic drain or upload.

## Negotiated source positions

New streaming phone-mic WALs can carry a capture root, sample epoch and first
sample ordinal. The microphone counts complete PCM16 samples before socket
and WAL delivery. Interruption rotates the sample epoch while preserving S1
frame numbering. A WAL crossing an uncertain boundary keeps its existing
custody path. Indexed ring WALs can carry independently witnessed pendant
coordinates. Auto-upload, manual hold, on-device-only capture and phone
retention continue to use their existing policies.

The cached mobile kill switch `mobile-wal-source-positions-off=true` stops
new source-position evidence and omits it from subsequent uploads. Missing
or false enables it. Existing WALs retain their indexed metadata. The server
can acknowledge only a completely proven bundle. See the
[server contract and rollback](../../../../backend/docs/listen_pusher_pipeline/changes/2026-11-30-wal-source-positions.md).
