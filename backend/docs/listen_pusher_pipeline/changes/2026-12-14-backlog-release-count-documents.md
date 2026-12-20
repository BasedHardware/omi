# Backlog releases count on their own documents

Every provider backlog release wrote its token to `{ns}_backlog_release/gate`, the document the heartbeat renews and
all committers share. On 2026-12-13, with the gate open to all owners at 5,000 an hour, about 61 `backend-integration`
instances aborted each other on it. In five-minute windows about 100 releases landed and about 1,300 failed, so the
real rate was about 1,250 an hour. The heartbeat lost the same race and the gate went stale in about 3% of samples.

Every release still reads the live gate inside the merge transaction. At rates of
120/hour or more, it picks one of up to 16 credit documents (`prepaid-00` through `prepaid-15`). An empty shard
reserves at most 16 tokens from the gate, including the release being committed.
The first result, debit and remaining credit commit together. Later releases
decrement prepaid credit, so the shared gate usually needs only a read.
Smaller limits retain the legacy per-release debit with no extra reads.

- **Mixed versions and rollback.** A legacy writer sees the full reservation.
  A new writer cannot spend unreserved capacity. Neither path refunds unused
  tokens. Unused credit can strand at most 15 tokens per shard under a stable
  policy. Rolling back needs no reset. The next heartbeat hour expires old credit.
- **Live controls.** The gate still enforces closure, freshness, eligibility,
  reach and projection checks. A credit needs the same window, rate and a
  matching debit in the gate. Malformed credit refuses the release.
- **Metrics.** The heartbeat reports the shared budget debited, including
  outstanding credit. Use the committed counter for actual published results.
  Verify both with interleaved old and new writers near exhaustion before rollout.
  Observe fresh latency, contention and heartbeat age before any rate change.
- **Cost.** At most one extra point read per large-rate attempt, one credit
  write per release and one additional gate write per refill. No shard scan.

The measurements below are for the earlier independent-counter prototype.
They do not establish throughput of the prepaid implementation.

Measured with both versions against development Firestore, 61 workers for 240 seconds:

| Version | Offered | Landed | Aborted | p50 | p95 | Heartbeat gap |
| --- | --- | --- | --- | --- | --- | --- |
| Count on the gate | 4.2/s | 683 | 326 | 2.86 s | 4.77 s | up to 47 s |
| Count documents | 4.7/s | 1,138 | 0 | 0.54 s | 0.91 s | 23 to 25 s |
| Count documents | 13.0/s | 3,117 | 0 | 0.53 s | 1.15 s | 24 to 25 s |

The last row is 46,755 an hour, above the planned 25,000. This change does not raise the rate.
