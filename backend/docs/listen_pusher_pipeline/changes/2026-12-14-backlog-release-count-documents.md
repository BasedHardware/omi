# Backlog releases count on their own documents

Every provider backlog release wrote its token to `{ns}_backlog_release/gate`, the document the heartbeat renews and
all committers share. On 2026-12-13, with the gate open to all owners at 5,000 an hour, about 61 `backend-integration`
instances aborted each other on it. In five-minute windows about 100 releases landed and about 1,300 failed, so the
real rate was about 1,250 an hour. The heartbeat lost the same race and the gate went stale in about 3% of samples.

Now a release only reads the gate. It writes its count to one of 16 documents, `tokens-00` to `tokens-15`, in the same
collection: `{"window": <heartbeat epoch hour>, "tokens_used": <int>}`.

- **Hourly cap.** Each document holds an equal share of `rate_per_hour` and the shares add up to it exactly, so the cap
  needs no shared total. A release picks one document at random. When that share is spent it is refused with `rate`
  and tries again on a later visit, so the last few tokens of an hour can stay unused.
- **Small rates.** Below 120 an hour one document is used, so a pilot of 2 an hour still releases exactly 2.
- **Hour.** It is still the hour of the heartbeat, never the committer's clock. A count from an earlier hour is zero. A
  count from a later hour, or one that does not parse, refuses with `closed`.
- **Gate document.** Its schema is unchanged and the heartbeat still copies `window` and `tokens_used`. Tokens an older
  revision counted there are taken off the budget before it is split.
- **Mixed versions.** An older revision reads only the gate, so during a rollout the two together can release up to
  twice the hourly rate. Rolling back needs no data change.
- **Metrics.** `omi_batch_pipeline_backlog_window_tokens_used` is now set by the heartbeat only, from the sum of the
  documents. A failed sum logs `outcome=spend_unread` and never stops the writer.

Measured with both versions against development Firestore, 61 workers for 240 seconds:

| Version | Offered | Landed | Aborted | p50 | p95 | Heartbeat gap |
| --- | --- | --- | --- | --- | --- | --- |
| Count on the gate | 4.2/s | 683 | 326 | 2.86 s | 4.77 s | up to 47 s |
| Count documents | 4.7/s | 1,138 | 0 | 0.54 s | 0.91 s | 23 to 25 s |
| Count documents | 13.0/s | 3,117 | 0 | 0.53 s | 1.15 s | 24 to 25 s |

The last row is 46,755 an hour, above the planned 25,000. This change does not raise the rate.
