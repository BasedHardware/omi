# pushdcustody: private-cloud audio windows in GCS

Implements pushd's `custodian` on the GCS JSON API: both PCM paths of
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
before the receipt becomes discoverable. Until then the route carries `pending_for`, so
Python's strict inventories can publish the pack if this process stops. Published retries verify those generations
without writing replacements. To stop new assignments, set
`AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT=0` and keep discovery on. To disable the
Go path entirely, return traffic to Python before switching off the Go opt-in.

Framed packs include the media-addressed manifest path and validate the frame
timeline. With `AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED` true (default), one
encoder per process may store FLAC after decoding verifies every byte and the
result saves at least five percent. PCM remains the fallback. The writer checks
the owner for each write, without caching an allow decision across writes. The window buffering, record barrier and projection queue that
call this writer belong to the session engine and are not here.

| Rule | Test |
| --- | --- |
| Python cohort boundaries and bucket selection, including pre-reservation and unlinked private media. | `TestPythonRegionalCohort`, `TestRegionalRolloutKeepsPreReservationMediaPrivate` |
| Regional publication waits for both objects, validates frame gaps and preserves the reservation and immutable generations across retries. | `TestRegionalReservationSurvivesRollbackAndPinsPublishedGenerations`, `TestRegionalFramesRequireConsistentGap` |
| Media then manifest commit with Python's paths, metadata and bytes; encrypted objects open as one sealed chunk; the receipt pins both exact generations and encodes as a `203`. | `TestCommitWritesMediaThenManifestWithPythonNamesMetadataAndReceipt` |
| The owner fence runs before every write: a refused owner never reaches storage. | `TestADeletingOwnerNeverWritesAudio` |
| A tombstone that appears during an upload erases exactly the generation this writer created and issues no receipt. | `TestATombstoneDuringUploadErasesExactlyThatGenerationAndIssuesNoReceipt` |
| Account deletion that begins during an upload erases the generation this call wrote, keeps a reused one, and returns the fence's refusal. | `TestAccountDeletionDuringUploadErasesOnlyTheNewGeneration` |
| An unreadable authority after the write issues no receipt and leaves the object for the retry or the deletion purge. | `TestAnUnreadableAuthorityAfterTheWriteIssuesNoReceiptAndKeepsTheObject` |
| Uploads are create-only: a retry reuses the committed objects and returns the same receipt; an object at the path with another digest is a collision. | `TestARetryReusesTheCommittedObjectsAndAnotherDigestIsACollision` |
| A storage failure keeps only its HTTP status, never an object name or the owner id. An invalid owner id or window writes nothing. | `TestStorageFailuresCarryNoOwnerIDAndInvalidInputWritesNothing` |
| `Commit` takes only a `pushd.SealedWindow` and calls `Verify` first: a window mutated after `Seal`, or the zero value, is refused with no fence check and no storage request. | `TestCommitRefusesAnInvalidOrMutatedWindowBeforeAnyStorageCall` |
