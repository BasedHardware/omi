# Closed Listen rollover replay (#29267)

The [native packet check](../record-seal-and-scheduling.md#native-record-wal-packet-hash-diff)
can return the existing completed Python job for an expired multipart upload whose
explicit target has rolled over from the phone's first session. The mismatch still
blocks every write path. The phone session stays unchanged. The initial lookup
alone carries the original target. Recovery, checkpoint, capture evidence and
active upload leases are excluded.

This candidate requires the existing enforce cohort, an explicit Python pin, two
completed session bindings and closed records, and an unexpired canonical result.
When token leases were off at intake, every committed unit must carry the exact
current seal and projection must have stamped that seal on the target as landed.
Mixed revision coverage or any conflicting revision or seal blocks replay.

Listen finalization can fence disconnect before the transport marker changes.
A stale active marker requires matching expired session and producer leases,
an identical token, a finalized server batch archive with retained bounds, and
a closed record audio barrier. Lease expiry alone proves no custody.

The check compares every
Opus packet against raw object generations and offsets from authenticated job
manifests. Neither time windows nor PCM can release a copy. The same live
authority and job snapshots must agree before and after proof.

The response uses the canonical polling handle. A lost reply requires another
multipart proof. No upload alias, receipt or negative cache entry is created.
The packet worker shares the existing single slot and five-second budget.
No flags or deployments change. Synthetic HTTP, poll and race coverage lives in
[the rollover tests](../../../tests/unit/test_record_wal_rollover.py).
