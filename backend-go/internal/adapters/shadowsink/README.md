# Batch shadow Postgres sink

Run the queue migrations first, then `Sink.Migrate`, on the **same database and
schema**. The sink has its own migration ledger and advisory migration lock. The
runtime needs SELECT on both migration ledgers, queue tenant DML and tombstone
reads, shadow table DML, and sequence usage. `New(pool, clock)` takes a
caller-owned pool separate from the queue's pinned guard sessions. Register
`shadowsink.Causes()` in `batchunit.Declaration`.

The five shadow tables retain admission facts, result digests, Python
observations, cursors and ledger usage. The result receipt references the
operation. Stored results contain a 32-byte SHA-256 digest, with no transcript
text or result URI. History and result idempotency are bounded by retention.
`Purge(ctx, before)` returns the total shadow rows deleted across the five tables.
It uses local record times and keeps rows at the cutoff. The queue owns its own
job retention.

## Erasure guarantee

The sink enforces erasure at the receiver. Each tenant transaction takes the
queue's shared transaction-scoped advisory lock and reads the same salted
tombstone as `queue_acquire_tenant` in a fresh READ COMMITTED snapshot.
The lock stays held through commit. An exclusive queue eraser either runs first,
in which case the sink refuses the write even if the original guard session has
died, or runs after the write and removes the shadow rows through foreign-key
cascades in the same transaction as the queue tombstone. The try-lock lets an
in-flight sink call return while an eraser waits for the call's outer guard.

`EraseOwner` deletes all five tables' rows for its authorized owner in one
statement. It can run in an admission scope before `Store.Erase` or independently
for cohort cleanup. `Store.Erase` and `Store.EraseQueue` already cascade to the
shadow rows, so their callers need no shadow callback for that cleanup. Permanent
refusal comes from the queue tombstone. The running shadow relies on its caller
to observe the Python deletion marker and initiate erasure.

## Report

`Report(ctx)` returns only count maps. It compares retained evidence in a single
database snapshot. P1 counts terminal coverage, P2 compares dispositions using
queue settlement, P3 compares usage for uploads with complete sibling evidence,
and P4 compares modeled operations for successful provider-route units with
Python's stored provider attempts. It also reports a changed frozen route. The
shadow makes zero paid calls. Incomplete evidence gets a `pending` verdict.
P5 needs Go conversation assignment and P6 needs an erasure signal that survives
cleanup. The report lists them as unmeasured. `Counts()` exposes the observer's
separate process-local counters.

| Rule | Test |
| --- | --- |
| Replays return the first receipt and preserve its digest. Another operation fails. | `TestPutKeepsFirstReceiptAndDigestAndRejectsAnotherOperation` |
| Queue erase deletes shadow rows and late result or admission writes are refused. | `TestQueueEraseCascadesAndRefusesLateSinkWrites` |
| Owner cleanup is tenant-scoped, including when IDs overlap. | `TestEraseOwnerOnlyRemovesThatOwnersRows` |
| A Go unit parked with `python_held` reports the held disposition, matching a Python hold. | `TestRecordedShadow` (`cmd/batchshadowd`, cases quarantined and missing-optional-field) |
| Purge expires all five tables and retains rows exactly at the cutoff. | `TestPurgeExpiresAllFiveTablesAndKeepsRowsAtTheCutoff` |
| Queue and shadow migrations coexist. Shadow checksums are verified on readiness and replay. | `TestMigrationsCoexistAreRepeatableAndRejectChecksumDrift` |
| A cursor starts empty and advances monotonically. | `TestCursorStartsAtZeroAndNeverMovesBackward` |
| The report compares the latest Python observation with queue settlement. | `TestReportUsesLatestPythonObservationAndQueueSettlement` |
| Observer events count new and reused work without I/O. | `TestObserverCountsNewAndReusedEvents` |
