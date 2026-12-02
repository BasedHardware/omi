# One overflow rule for every recording, with per-vendor in-flight slots

SCA-5986 (David, 2026-11-30). The 25→100 vendor-routing ramp tripped at 20:01Z on 11-30:
- Admission-time overflow sent every new FRESH and RECENT English admission to Modulate while those backlogs were old.
- Modulate slowed under about 4x our usual concurrency, and our latency breaker opened.
- Failover then reached Soniox, which answered 429s.
- `vendor_held` rose to about 470.

Now:
- **Admission** always starts a GPU-capable unit on the GPU and stamps the ones a vendor may take (`overflow_language`).
- **The pump** (`utils/batch_pipeline/overflow_pump.py`) moves stamped units that waited past
  `BATCH_VENDOR_OVERFLOW_ENTER_SECONDS` to a vendor, oldest first and whatever their priority. It moves a unit only
  into a free vendor slot. Units that don't fit stay in the GPU ring.
- **Vendor in-flight slots** are fleet-wide, in Redis. Each vendor has a bound (Modulate 16, Soniox 6 by default),
  tunable per vendor with `max_in_flight` in `BATCH_VENDOR_HEALTH_THRESHOLDS`. Slots cover all vendor traffic. A
  unit that finds every vendor full waits in `provider_pending`. It is never held or failed for lack of a slot.
- **The latency breaker** allows 15 s (degraded) and 60 s (open) per audio minute on top of its flat bounds.

`BATCH_VENDOR_OVERFLOW_PRIORITIES` is retired, and the production overlay drops it.
`BATCH_VENDOR_OVERFLOW_ENABLED=false` stops all overflow.

[Contract](../../listen_pusher_pipeline.mdx#batch-vendor-overflow-priorities),
[runbook](../../runbooks/batch-vendor-routing-capacity.md#overflow-when-the-gpu-floor-is-full).
Coverage:
- `tests/unit/test_batch_vendor_overflow_pump.py`;
- the outage drills in `tests/unit/test_batch_vendor_outage_drills.py` (real store, GPU ring and provider stage);
- `tests/unit/test_batch_vendor_overflow.py`.
