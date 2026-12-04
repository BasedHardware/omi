# Postgres batch store

Use `New(pool, enqueuer)` with the queue database. Run queue migration before
`Store.Migrate` and check both stores' readiness. The administrative checksum
ledger, `schema_batchstore`, records migration contents independently of
tenant data. Append numbered migrations.

The owner epoch row serializes batch mutations. Preparation records an inert
sibling set. `PrepareUpload` also reserves the content key and inventories
the original archive. Use that method when the full staged upload is known.
Activation compares the external ledger receipt and calls `EnqueueBatchTx`
inside the transaction that releases the whole sibling set. The queue seam
applies its registry, entitlement, initialization and erased-key rules. Missing
wiring fails closed when activation requires jobs.

`SettleAllowance` requires a live owner scope and the reconciler's trusted
clock. A release requires the exact current funded queue generation. The
owner transaction inserts released jobs and advances batch states together.
Expired inputs remain in custody for cleanup. The entitlement event reconciler
must call this method after recording a verified queue entitlement snapshot.
`TestSmokeReplayReachesCheckpoint` in the replay command covers release and
expiry.

Commit receives the immutable receipt from the queue job, then records it,
reads a bounded snapshot and applies the merge rule under the owner row lock.
The return includes durable log receipts for replay. Projection loads the frozen
intake envelope and persists reference-only settlements under the same owner lock.

Scoped erasure requires an independently verified authority before
`FenceErase`. Artifacts are listed after the fence. Each object deletion
acknowledges a specific object generation and privacy generation. Once the
page acknowledgments cover the scope, row removal retains only committed
predecessor edges. The account-wipe coordinator deletes objects before
`EraseQueue` cascades the remaining tenant data.

| Rule | Postgres test |
| --- | --- |
| The first content handle and digest win, and a failed activation rolls back sibling releases. | `TestAdmissionIsIdempotent` |
| Workers serialize the drain, preserve the seed on replay, and use binary64 capture with C-collated segment ties. | `TestConcurrentWorkersDrainOneExactOwnerChain` |
| A crash before queue acknowledgement leaves every outstanding successor recoverable, even across several drain pages. | `TestCommitReplayRecoversEverySuccessorAfterCrash` |
| A compute grant survives exact replay and rejects changed or settled claims. | `TestGrantBindsTheCurrentExternalClaim` |
| Replaying a paid intent never authorizes a new send and its settled receipt is immutable. | `TestPaidReservationAndReceiptReplay` |
| An edited migration fails both migrate and readiness while extra versions remain compatible. | `TestEditedMigrationIsRefused` |
| Every tenant table has a direct cascading queue tenant FK. | `TestEveryBatchTableCascadesFromQueueTenants` |
| Erasing one tenant removes each populated batch table row and prevents reseeding. | `TestEraseQueueLeavesZeroRowsInEveryBatchTable` |
| Scoped erasure requires a fence and retains rows until the exact object generation is acknowledged. | `TestScopedEraseRequiresFenceAndExactObjectGeneration` |
| Projection advances in order and accepts only identical settlement replays. | `TestProjectionSettlesAndReplaysCommittedEntry` |
| External settlement rolls back the result and attempt when the queue transition fails. | `TestExternalSettlementRollsBackWhenQueueRefuses` |

| Lease fencing rule | Check |
| --- | --- |
| Replacing a still-leased queue token prevents the old paid claim from creating a reservation. | `TestPaidReservationRejectsReplacedLease` |
