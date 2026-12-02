# Vendor overflow after ten minutes, with four times the vendor slots

Production settings only (step 1). No code path and no flag is new: both settings exist since the
[one-rule change](2026-11-30-batch-vendor-overflow-one-rule.md) and were unset in production.

| Setting | Before (code default) | Now (prod overlay) |
| --- | --- | --- |
| `BATCH_VENDOR_OVERFLOW_ENTER_SECONDS` | 1200 | 600 |
| `max_in_flight` for Modulate in `BATCH_VENDOR_HEALTH_THRESHOLDS` | 16 | 64 |
| `max_in_flight` for Soniox in `BATCH_VENDOR_HEALTH_THRESHOLDS` | 6 | 20 |

Set on backend-sync, backend-sync-backfill and backend-integration; backend-projection-pump inherits
integration's values. Fleet-wide: neither setting can be per account. Until the train that carries this
overlay serves, these are targets, not the running state.

## Why (production, read-only, 2026-12-01)

- The slots were the limit. `omi_batch_pipeline_vendor_in_flight` equalled `_in_flight_limit` (16 and 6)
  in every 2-hour sample of 30 hours. `omi_batch_pipeline_vendor_slot_waits_total` rose by about 676 a
  minute for Modulate and 188 for Soniox.
- The pump moved 793 units in 24 hours (`omi_batch_pipeline_vendor_overflow_diverted_total`) while about
  1.5 million ready units waited for the GPU. The median GPU wait in the recent class was about 5 hours
  with all 12 workers busy. Nearly every pump pass read 100 rows and moved none.
- With the slots full the vendors served about 71 Modulate and 24 Soniox calls a minute: about 4.4 and 4
  calls a minute per slot (a slot is held about 14 s, from mint to settle).
- Both vendors have served more without refusals: Modulate 243 calls a minute for ten minutes (25 Nov)
  and 283 (30 Nov); Soniox 100 to 140 a minute for 5 to 10 minutes (24 and 25 Nov).
- Vendor-side limits on our accounts: Modulate 500 concurrent requests on the batch model; Soniox 50
  concurrent transcriptions and 1,000 requests a minute (a job is 4 to 5 requests; refusals began at 244
  to 284 jobs a minute on 30 Nov).

64 Modulate slots are about 285 calls a minute, the rate already served cleanly, and 13% of Modulate's
concurrency limit. 20 Soniox slots are about 80 jobs a minute, 320 to 400 requests, under half of
Soniox's request limit.

## What each setting changes, by reader

- **Admission** (`database/batch_pipeline_intake.py`, backend-sync and backend-sync-backfill) stamps a
  unit's `overflow_due_at` as admission time plus the enter seconds. The pump first reads a unit at that
  time, so a unit stamped under 1200 keeps its 20 minutes.
- **The pump** (`utils/batch_pipeline/overflow_pump.py`, backend-integration) moves a stamped unit that
  has waited the enter seconds into a free slot, oldest first.
- **Slots** bind where vendor calls are minted (the provider stage and the pump, backend-integration).
  The admission services read the same JSON for the health gauges only, so every service exports one
  `omi_batch_pipeline_vendor_in_flight_limit`.
- **The saturation sampler** (`utils/batch_pipeline/gpu_overflow.py`, backend-sync) reads the same enter
  seconds. It has two production callers. The FRESH-lane upload gate on backend-sync (SCA-5315, restored
  2026-11-30) starts a new English unit on a vendor while its priority class reads saturated, and the
  legacy capacity fallback keeps a fresh upload of a legacy-on owner on legacy sync. A class now reads
  saturated when its oldest admissible unit is 10 minutes old (20 before) with at least 300 waiting,
  and stops below 5 minutes (10 before) or under 150 waiting. Units the upload gate starts on a vendor
  wait in `provider_pending` for a slot and are not bounded at admission, so the larger slot bounds are
  also what serves them.
- The GPU worker chart reads neither setting.

## Known limits

- Only units stamped at admission can move: English, inside the vendor-routing cohort, legacy `draining`
  or `dark`, admitted by a build with the stamp, and not started on a vendor by the upload gate. The
  backlog admitted before the stamp is not drained by this change.
- A due unit that the pump reads while no vendor for its language is allowed (breakers open, or a
  degraded vendor shedding that read) loses its stamp and stays a GPU unit. More units are due sooner at
  600, so more are exposed during an outage of both vendors. Pinned by
  `test_with_every_vendor_breaker_open_units_stay_in_the_gpu_ring`.
- Modulate is prepaid. Its credits ran out on 1 Dec from about 15:00 to 17:10 UTC. More vendor traffic
  shortens the runway: check the balance and auto top-up before this serves.
- The `omi-batch-vendor-overflow-spend` alert ($50 in 24 hours, 833 Modulate audio-hours at $0.06) is
  unchanged and will fire while the Modulate slots stay full: 64 slots carry about 114 audio-hours a day
  per second of mean unit length, so any mean above 7.3 s crosses it.
- The slot bounds in `config/batch_pipeline_vendor_health.py` were set from the 30 Nov trip (Modulate's
  breaker opened near 35 to 45 in flight, before the latency bound grew with audio length; Soniox
  answered 429s near 7). 64 and 20 are above those points. Watch
  `omi_batch_pipeline_vendor_breaker_state` and the 429 share after the train.
- More slots are the next step, after the vendors answer on limits.

## Rollback

Remove the two lines from each of the three services in `backend/deploy/runtime_env/prod.overlay.yaml`
and re-render (1200 s, 16 and 6). `BATCH_VENDOR_OVERFLOW_ENABLED=false` stops all overflow; every capable
unit then stays on the GPU. Units already moved finish on their vendor.

## Coverage

Old values against the served ones on the drill chain (real store, GPU ring, pump, provider stage and
ordered merge; fake vendors), with the shipped route table and the overlay's own values:

- `tests/unit/test_batch_vendor_overflow_served_values_drills.py`: a unit that waited 700 s is on the GPU under 1200 and
  moved under 600, one that waited 500 s is on the GPU under both; a unit stamped under 1200 keeps 20
  minutes; a 400-unit backlog fills exactly 16 and 6 slots before and 64 and 20 now and the fake vendors
  never see more (66 against 252 calls a minute, backlog transcribed by 1,580 s against 710 s) while
  Japanese units keep getting slots; with Modulate's breaker open nothing moves to it; with both open
  nothing moves, nothing is held and every unit commits on the GPU.
- `tests/unit/test_batch_vendor_route_table_prod.py`: the overlay values parse through the real readers,
  stay at or below half of each vendor's concurrency limit, are equal on every reader and are on no
  other service.
- `tests/unit/test_batch_vendor_overflow.py`: the saturation sampler at 1200 against 600.

[Contract](../../listen_pusher_pipeline.mdx#batch-vendor-overflow-priorities),
[runbook](../../runbooks/batch-vendor-routing-capacity.md#overflow-when-the-gpu-floor-is-full).
