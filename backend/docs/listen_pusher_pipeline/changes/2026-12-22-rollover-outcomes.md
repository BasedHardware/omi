# Closed rollover outcomes

Both upload routes now count final answers from the expired session mismatch
branch in `omi_record_wal_handoff_rollover_total{route,outcome}`. Routes are
`sync` and `receipt`. Each request contributes at most once. Retries count
separately. The existing upload attribution switch applies.

`skip_*` names the first exclusion in evaluation order, including capture
evidence, recovery, targeting and enforce cohort selection. Proof refusals
separate authority, missing attestation, packet coverage, contention, deadlines
and limits. A packet match without exact coverage is `inexact_match`. Only the
original replay response with HTTP 202 and completed status counts as
`replayed`. This measures server answers, not delivery or phone deletion.

[Packet proof](../record-seal-and-scheduling.md#native-record-wal-packet-hash-diff),
reads, writes, privacy checks, existing counters and flags are unchanged.
[Synthetic route and race tests](../../../tests/unit/test_record_wal_rollover.py)
cover the boundary. No rollout change.
