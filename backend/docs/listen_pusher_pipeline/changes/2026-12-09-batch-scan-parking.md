# Batch fixed-scan cut: scan parking, leader-only sweep, idle coalescing poll (SCA-7495 PR-3)

Kill switch `BATCH_SCAN_PARKING`, on by default. Only `off` restores today's pages, sweep fan-out and poll.

## Why

Hourly reads regressed on created units over 72 h. The Python Batch `serving` and `projection_followup`
origins have an intercept of about 3,356 reads/s at zero new units. They keep re-reading the same standing
stock: blocked or incomplete rows on every lap, the same projection page on every serving instance, and a
coalescing poll every 2 s for about a dozen groups a day. See
`omi-workspace/data/reports/2026-12-09-go-batch-phase2-and-privacy-plan.md` §1.3 and §3.

## What

- **Parking** (`database/batch_pipeline_scan_parking.py`).
  - Two kinds of row move their own discovery clock forward and record the new value as `parked_until`, with a
    `parked_step` counter:
    - a sync-policy finish-page row whose attempt was blocked;
    - an async follow-up row whose validated attempt ended incomplete.
  - The clocks are `projection_finish_due_at` and `projection_followup_due_at`.
  - The hot pages already filter on these clocks, so a parked row costs no read until it is due. There is no
    new query and no new index.
  - The finish page now reads clocks up to *now*, not `inf`. When the switch is off it reads up to `inf`
    again.
  - The delay starts at 60 s, which is today's follow-up defer, doubles on each park while the row stays
    unchanged, and is capped at 3600 s.
  - Each park write is fenced on the exact result preimage.
- **Unparking.**
  - Any receipt state move, including hold release, restamps both clocks to now through
    `projection_finish_state_fields`. That unparks the row and restarts the backoff.
  - Quarantine settle (`Serving.reconcile(..., recovered=...)`) unparks the recovered unit and the rest of
    its content.
  - A sibling's commit owes that sibling a targeted follow-up. Its `complete_content` closes the whole content.
    Targeted and owed attempts never consult the clocks.
  - Recovery and erasure read rows by id or through other indexes.
  - A lost wake costs at most one timer.
- **Leader-only sweep.** A periodic serving pass runs `Projector.sweep()` only on the instance that holds the
  maintenance lease. Explicit `/reconcile` requests, commit wakes and owner drains still run everywhere.
- **Coalescing drain.** The upload-coalescing loop polls every 60 s while its last scan found nothing due. It
  keeps 2 s while groups are due.

## Rollout and readback

- Ship-on. Rollback is `BATCH_SCAN_PARKING=off`; rows already parked return within 3600 s.
- Proof number: the serving and follow-up read intercept is ≤ 1,800 reads/s. Upload-to-transcript p90 and v3
  `FINISH_TO_VISIBLE` p95 must be no worse than the 7-day baseline.
- Metrics: `omi_batch_pipeline_scan_parking_total{page,outcome}` and
  `omi_batch_pipeline_serving_sweep_total{outcome}`.
- Parking acts only where the finish and follow-up clock backfill markers report complete. Otherwise the
  legacy pages run unchanged.
