# Charge held audio at its stored size

[Held live audio](../entitlement-and-caps.md#cap-held-live-audio-and-durable-redrive) reserves
capacity in blocks of 64 minute slots. A slot is 128 KiB, and it was charged in full
even for a 10 ms clip. Shipped Windows builds send 10 ms of zeros every 15 seconds of
silence, so an idle app could reach the 8 GiB monthly limit with a small part of it
really stored. From then on Listen closed each of its sockets with 1011.

A block is now settled at the encrypted size of its fragments, both at close and before
the next block is acquired. The reservation before upload, the 8 GiB limit, the wire and
the stored audio are unchanged. No frame is matched or dropped, so the
[idle heartbeat](2026-12-24-listen-idle-heartbeat.md) negotiation stays independent.

The group limit still counts every clip and rises from 100,000 to 300,000 a month. One
always-idle legacy socket makes about 5,760 groups a day, so 100,000 lasted 17 days.
Two such sockets can still reach the new limit late in the month.

## Rollout

On with the Listen deploy, no flag. Months already counted are not rewritten. Watch
`omi_held_content_live_storage_quota_refusals_total` and
`event=stt_cap_live_held outcome=refund_deferred`. Rollback is the preceding image. Its
counters stay valid: they never hold less than the live objects. Old versions of deleted
fragments that the bucket still keeps are not counted, as before. They hold more for
journal writes, open blocks, blocks stranded by a killed writer or a failed refund, and
months charged under the old rule.
