# One QA owner for signed S1 rollover proof (#29267)

A QA account can fall outside the [packet cohort](../record-seal-and-scheduling.md#native-record-wal-packet-hash-diff).
To check both upload routes without increasing the percentage, set
`RECORD_WAL_ROLLOVER_S1_OWNER_KEY` to exactly one lowercase SHA-256 hex digest
of the authenticated owner's UTF-8 ID on backend-sync. An empty or malformed
value, including a list, selects nobody. Clear the key after verification.

The extra owner can attempt the [strict S1 proof](2026-12-22-rollover-legacy-s1.md)
only while packet enforcement is active at a positive percentage.
A verified manifest, session lineage, consent and matching committed packets
are still required. A successful replay returns the existing completed job.
This key cannot authorize unsigned requests or change ordinary packet checks.
The [unsigned trial](2026-12-22-unsigned-rollover-replay.md) uses a separate
environment variable with an independent version pin on the same secret.

[HTTP tests](../../../tests/unit/test_record_wal_rollover_s1.py) cover both
routes with synthetic audio and in-memory storage. Production backend-sync uses version 2 of the
selector secret for the dedicated QA device. After verification, pin version 1
(the inactive value), regenerate the runtime manifest and deploy again.
Confirm the serving revision references version 1 before ending the trial.
