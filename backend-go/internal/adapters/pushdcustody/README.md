# pushdcustody: private-cloud audio windows in GCS

Implements pushd's `custodian` on the GCS JSON API: the unframed path of
`audio_outbox.commit_pcm_window` → `commit_capture` → `storage.archive_capture_bytes`. By default one
window becomes `raw-live/{uid}/{name}/{sha256}.bin[.enc]` and then
`audio-outbox/{uid}/{name}/{manifest sha256}.bin[.enc]` in the private-cloud-sync bucket.
An `enhanced` owner's objects are sealed with `crypt.SealAudioChunk`, the same
length-prefixed AES-GCM chunk Python's `encrypt_audio_chunk` writes. Names, metadata and
manifest bytes come from `internal/pushd`, which checks them against Python's output.

With `PUSHD_REGIONAL_RAW_LIVE=on` and Python's raw-live switch enabled, each
conversation-linked media path reserves its bucket in `users/{uid}/raw_live_routes`.
The Python 64-bit cohort selects new routes only. Existing private media stays private.
Regional manifest names use the media digest. Both immutable generations must commit
before the receipt becomes discoverable. Published retries verify those generations
without writing replacements. To stop new assignments, set
`AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT=0` and keep discovery on. To disable the
Go path entirely, return traffic to Python before switching off the Go opt-in.

This writer omits framed packs (`frame_schema`, a cohort flag), FLAC
compaction, and the live-privacy lease. Each is optional in Python; this writer produces what
Python produces with them off. The window buffering, record barrier and projection queue that
call this writer belong to the session engine and are not here.

## Failed erasure and restart

If an upload crosses a tombstone or destructive gate, pushd records the
exact bucket, path, generation, media route and conversation under
`custody_erase_owners/{uid}/pending_custody_erases/{hash}`. This server-side
row survives deletion of the user subtree. Its key covers the bucket, path
and generation. It contains no audio. No discovery, backfill or migration of
earlier test rows runs here.

Staging reads the media route. Before publishing a new receipt, Go and
Python check both exact generations in the transaction that updates the
route. A conflicting publisher must retry and refuse an outstanding erase.
A published receipt prevents staging. Published replay only verifies the
existing generations.

A row records work. Before DELETE, a separate transaction requires the
matching conversation tombstone and accepted `conversation_erasure_jobs`
record. A non-cascade delete can hide a conversation without requesting
audio erasure. A bare tombstone, deferred hold, unrelated gate or uncertain
authority leaves work pending. Pushd never borrows another worker's gate.

The transaction checks the owner, hold and route, then acquires
`legal_hold_deletion_gates/{uid}` with kind `pushd_audio_erasure` and
`remote_inflight=true`. It binds the conversation, generation key and job
acceptance time. Hold placement and cooperating publishers cannot overtake
this claim. Only successful deletion or confirmed absence of the exact
generation permits the settlement transaction to recheck authority, release
the gate and remove the row. A timeout holds the window without a seal or
ACK. A create collision checks for pending cleanup before reuse.

A fresh writer can call `RetryErase` on a discovered row. The test supplies
that call. No automatic consumer runs here. An ambiguous remote result can
keep the account gate closed indefinitely, including to legal hold placement
and other deletion work. A concurrent wipe admission or changed acceptance
can also block settlement. Never clear this gate by age. Keep rollout off
until the privacy executor can reconcile these cases and every writer uses
the same authority. Firestore cannot serialize a direct storage mutation or
an out-of-protocol hold or route write.

## Late completions still require a deletion owner

The proposed consumer is the privacy deletion executor. Integrate pending
row discovery before the cascade in
`backend/database/conversation_batch_purge_jobs.py:run_erasure_job` and
before account wipe in `backend/services/users/account_deletion.py`. The
account executor must adopt unfinished work under its own authority when
the account marker blocks the socket's fenced transactions. A socket cannot settle an upload for
which it never received a generation. The account recheck can detect residue
but does not remove it. This follow-up requires coordination with storage
and privacy owners before enabling traffic.

1. Persist an erasure task with the deletion epoch before the first listing.
   Keep it outside the subtree being purged. Reconcile outstanding pushd rows
   before deleting user metadata. Preserve the narrow scope for a conversation
   deletion, including merge destinations and shared references.
2. Fence new writes and track in-flight uploads across all writers. Reconcile
   object-finalize events and rescan both private and regional buckets for
   all versions of `raw-live` and `audio-outbox`. Keep the task pending until
   all writers have drained and a verified final scan is empty. Without a
   proven upload lifetime or drain, two empty listings cannot close the task.
3. Reacquire the destructive-operation gate and recheck holds and published
   receipts before every attempt. Park held or pinned objects for authorized
   disposition. Record each eligible generation before deleting it and retry
   lost replies conditionally. Retain failures for reconciliation and alert
   on overdue tasks. Never issue a replacement upload or a custody ACK.

| Rule | Test |
| --- | --- |
| Python cohort boundaries and bucket selection, including pre-reservation and unlinked private media. | `TestPythonRegionalCohort`, `TestRegionalRolloutKeepsPreReservationMediaPrivate` |
| Regional publication waits for both objects, validates frame gaps and preserves the reservation and immutable generations across retries. | `TestRegionalReservationSurvivesRollbackAndPinsPublishedGenerations`, `TestRegionalFramesRequireConsistentGap` |
| Media then manifest commit with Python's paths, metadata and bytes; encrypted objects open as one sealed chunk; the receipt pins both exact generations and encodes as a `203`. | `TestCommitWritesMediaThenManifestWithPythonNamesMetadataAndReceipt` |
| The owner fence runs before every write: a refused owner never reaches storage. | `TestADeletingOwnerNeverWritesAudio` |
| Authorized erasure targets only the exact generation and issues no receipt. | `TestATombstoneDuringUploadErasesExactlyThatGenerationAndIssuesNoReceipt` |
| An unreadable authority after the write issues no receipt and leaves the object for the retry or the deletion purge. | `TestAnUnreadableAuthorityAfterTheWriteIssuesNoReceiptAndKeepsTheObject` |
| Uploads are create-only: a retry reuses the committed objects and returns the same receipt; an object at the path with another digest is a collision. | `TestARetryReusesTheCommittedObjectsAndAnotherDigestIsACollision` |
| A storage failure keeps only its HTTP status, never an object name or the owner id. An invalid owner id or window writes nothing. | `TestStorageFailuresCarryNoOwnerIDAndInvalidInputWritesNothing` |
| `Commit` takes only a `pushd.SealedWindow` and calls `Verify` first: a window mutated after `Seal`, or the zero value, is refused with no fence check and no storage request. | `TestCommitRefusesAnInvalidOrMutatedWindowBeforeAnyStorageCall` |
