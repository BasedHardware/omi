# Exact repeated packets during rollover replay (#29267)

A phone can send the same Opus packet many times during a pause. The
[legacy S1 check](2026-12-22-rollover-legacy-s1.md) required each packet to
belong to a unique four-packet anchor before the packet comparison could
walk to its neighbours. This refused a file even when the committed audio
and every source coordinate matched.

For a source-qualified replay, start with the same unique anchors. A step
outside the anchors must repeat the preceding or following placed packet
exactly in both streams and stay in the same archive pack. The full file
must fit the original 2 ms clock tolerance. Every placement still needs a
unique matching source coordinate, a committed slice and the same capture
session. A pack with no anchor cannot be filled from an adjacent pack.

[Both upload routes](../../../tests/unit/test_record_wal_rollover_pauses.py)
are covered with synthetic packets. The normal comparison without S1 is
unchanged. No new reads, writes, flags or time budgets. Deployment changes
the existing enforce cohort. Compare s1_replayed and s1_not_attested by
route and check s1_timed_out and s1_skipped_busy before any wider rollout.
These counts include repeated attempts.
