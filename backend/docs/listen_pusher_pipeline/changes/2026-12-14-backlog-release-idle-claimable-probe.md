# Automatic held-audio release checks claimable queues instead of a 24h due window

`IdleGate` (`backend/utils/backlog_release.py`) now keeps the capped raw `ready_for_capacity` count as a fast path, and
when raw counts exceed the idle limit (64 `fresh + recent` or 32 `deep`) it runs a bounded read-only snapshot probe
(`claimable_ready.within_limits` in `backend/utils/batch_pipeline/claimable_ready.py`) over the 64 active scheduler
rings.

On 2026-12-14, two newly privacy-blocked queues (#27923: 68 units due 15.8h ago and 84 units due 10.6h ago) exceeded
the 64-unit limit inside #28396's 24-hour `since` window, holding `IdleGate` shut (`not_idle`) through quiet morning
hours while `omi_batch_pipeline_claimable_ready_units` was 20 `fresh`, 27 `recent`, 0 `deep`. Probing active rings
head-first skips privacy- and duration-blocked FIFOs in O(1) without walking parked tails, stops early once either
threshold is met, and fails closed on missing/broken links, timeouts, or read-budget exhaustion.

The thresholds, the owner's 5 hours a day, the fleet budget (20 audio hours an hour, 400 a day) and the kill switch
`BACKLOG_RELEASE_ENABLED` are unchanged. The HPA signal and the parked queues themselves are not touched; those stay
with #27923.

Contract: [`stt-cap-dispatch.md`](../../stt-cap-dispatch.md), the Idle row.
