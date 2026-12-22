# Closed Listen rollover replay (#29267)

The [native packet check](../record-seal-and-scheduling.md#native-record-wal-packet-hash-diff)
can return the existing completed Python job for an expired multipart upload whose
explicit target has rolled over from the phone's first session. The mismatch still
blocks every write path. The phone session stays unchanged. The initial lookup
alone carries the original target. Recovery, checkpoint, capture evidence and
active upload leases are excluded.

This candidate requires the existing enforce cohort, an explicit Python pin, two
completed session bindings and closed records, a current native upload revision
on every committed unit, and an unexpired canonical result. It compares every
Opus packet against raw object generations and offsets from authenticated job
manifests. Neither time windows nor PCM can release a copy. The same live
authority and job snapshots must agree before and after proof.

The response uses the canonical polling handle. A lost reply requires another
multipart proof. No upload alias, receipt or negative cache entry is created.
The packet worker shares the existing single slot and five-second budget.
No flags or deployments change. Synthetic HTTP, poll and race coverage lives in
[the rollover tests](../../../tests/unit/test_record_wal_rollover.py).
