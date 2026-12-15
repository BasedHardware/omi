# pushdcustody: private-cloud audio windows in GCS

Implements pushd's `custodian` on the GCS JSON API: the unrouted, unframed path of
`audio_outbox.commit_pcm_window` → `commit_capture` → `storage.archive_capture_bytes`. One
window becomes `raw-live/{uid}/{name}/{sha256}.bin[.enc]` and then
`audio-outbox/{uid}/{name}/{manifest sha256}.bin[.enc]` in the private-cloud-sync bucket.
An `enhanced` owner's objects are sealed with `crypt.SealAudioChunk`, the same
length-prefixed AES-GCM chunk Python's `encrypt_audio_chunk` writes. Names, metadata and
manifest bytes come from `internal/pushd`, which checks them against Python's output.

Not ported, on purpose: the regional raw-live route (`AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED`
with Firestore route reservations), framed packs (`frame_schema`, a cohort flag), FLAC
compaction, and the live-privacy lease. Each is optional in Python; this writer produces what
Python produces with them off. The window buffering, record barrier and projection queue that
call this writer belong to the session engine and are not here.

| Rule | Test |
| --- | --- |
| Media then manifest commit with Python's paths, metadata and bytes; encrypted objects open as one sealed chunk; the receipt pins both exact generations and encodes as a `203`. | `TestCommitWritesMediaThenManifestWithPythonNamesMetadataAndReceipt` |
| The owner fence runs before every write: a refused owner never reaches storage. | `TestADeletingOwnerNeverWritesAudio` |
| A tombstone that appears during an upload erases exactly the generation this writer created and issues no receipt. | `TestATombstoneDuringUploadErasesExactlyThatGenerationAndIssuesNoReceipt` |
| An unreadable authority after the write issues no receipt and leaves the object for the retry or the deletion purge. | `TestAnUnreadableAuthorityAfterTheWriteIssuesNoReceiptAndKeepsTheObject` |
| Uploads are create-only: a retry reuses the committed objects and returns the same receipt; an object at the path with another digest is a collision. | `TestARetryReusesTheCommittedObjectsAndAnotherDigestIsACollision` |
| A storage failure keeps only its HTTP status, never an object name or the owner id. An invalid owner id or window writes nothing. | `TestStorageFailuresCarryNoOwnerIDAndInvalidInputWritesNothing` |
| `Commit` takes only a `pushd.SealedWindow` and calls `Verify` first: a window mutated after `Seal`, or the zero value, is refused with no fence check and no storage request. | `TestCommitRefusesAnInvalidOrMutatedWindowBeforeAnyStorageCall` |
