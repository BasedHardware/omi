# Batch object erasure

| Guarantee | Test |
| --- | --- |
| A delete uses both the named object generation and its matching precondition. A replaced object survives. Foreign buckets, foreign owners, traversal, and mismatched URI fragments fail before RPC. | `TestGenerationMatchedDeleteLeavesReplacement` |
| Prefix cleanup lists all object versions, follows empty continuation pages, deletes each listed generation, and verifies an empty prefix. Protection excludes the new generation. | `TestPrefixEraseEnumeratesVersionsAndVerifiesEmpty` |
| The live Firestore read rejects an early, missing, or stale intent. Erasure leaves the privacy document and its memo token untouched. | `TestAuthorityRejectsForgedAndEarlyEraseAndDoesNotWrite` |
| A refused intent performs no journal write, fence, object delete, or row delete. | `TestUnverifiedEraseNeverJournalsFencesOrDeletes` |
| Every object page, including crash-orphan prefixes, completes before job and batch row deletion. An object failure preserves inventory for retry. | `TestEraseDeletesEveryObjectPageBeforeAnyRow` |
| PA-4 waits for an in-flight guard at job deletion and refuses enqueue or continuation under an erased key. | `TestEraseJobWaitsForGuard`, `TestEnqueueRefusesErasedKey` |
| GPU cleanup starts at the original durable fence time plus the maximum GPU lease plus ten minutes. A settle after completed erasure fails. | `TestEraseWaitsForDurableGPUDeadlineThenRejectsLateSettle` |
| Protection raises the generation floor and keeps the batch owner. The same tenant can admit a new key. Replaying an account erase after an actual pre-erase Postgres snapshot leaves zero tenant, queue, or batch rows and retains the salted account tombstone. | `TestRestoreReplaysPreEraseSnapshotToZeroRows` |
| A malformed or incomplete journal is rejected before replay starts. | `TestReplayValidatesWholeJournalBeforeErasing` |
| Retention refuses held, future-due, foreign, and unpinned artifacts. It checkpoints a successful artifact delete before pruning receipts older than the separate 45-day cutoff. | `TestRetentionRejectsHeldFutureAndForeignArtifacts`, `TestRetentionSeparatesArtifactCheckpointFromReceiptDeadline` |

The live backend must wait for existing guards and close the affected queue
keys before the first object operation. PA-4 covers final job deletion.
Platform still owns the earlier queue fence. A live integration test must
hold a conversation guard open, observe zero storage calls, release the
guard, and verify cleanup. Its GPU counterpart must probe settle during the
pending window, before the queue row is deleted. These tests gate serving.

Pinned legacy batch and syncing objects are deleted by inventory receipt.
Crash-orphan listing uses a Go-exclusive prefix under
`batch-pipeline/<namespace>/owners/<sha256(owner)>/go/`. GPU staging and
result writers must use `<privacy_generation>/<engine_epoch>/<sha256(unit)>/` below it.
Inventory names the exact unit subprefix for conversation or cancellation and
the old generation prefix for protection. Release must verify all writers
and durable reservations follow that layout before enabling erasure for a
served owner.
