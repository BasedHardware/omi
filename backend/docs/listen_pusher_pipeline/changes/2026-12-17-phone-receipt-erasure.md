# Phone receipt erasure

The [measurement worker](../sync-and-recovery.md#phone-first-receipt-safeguards)
is off by default and has no live input. A separate failed-attempt row
survived a recording delete in the emulator. The worker therefore updates
only a pre-existing ledger under the recording's ID. The original recording
and ledger creation timestamps, privacy generation and deletion authority
must still agree inside that transaction. A conflicting send number
invalidates the history across workers. An unverifiable write stops the
worker without affecting uploads or the deletion path.

Previously a failure between hard deletion and the separate ledger delete
could leave a sibling after the parent had disappeared. The same two deletes
now commit together. Tests in `tests/integration/test_phone_sync_receipts.py`
cover rollback, retries, rootless account erasure, expiry before physical
cleanup, denied client access and aggregate-only diagnostics.

Live use remains blocked. A client must independently account for every
physical send and authenticate the closing count. Recording membership,
capture clock alignment and erasure for unbound attempts remain unverified.
A winning upload timestamp alone cannot establish first receipt.
