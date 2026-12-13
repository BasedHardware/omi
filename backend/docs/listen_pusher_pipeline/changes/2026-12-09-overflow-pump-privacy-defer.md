# Privacy-blocked rows leave the overflow pump's scan (2026-12-09)

Issue: BasedHardware/omi#27881. Builds on #27885 (the pump reads past a page whose moves raised).

## What changed

The GPU-to-vendor overflow pump scans the 100 oldest due overflow-stamped ready rows (`aged_ready`,
ordered by `overflow_due_at`). For an owner the batch privacy fence blocks, the move and the settle are
full job writes that the store flush fence refuses (`BatchPrivacyBlocked`), so those rows stayed at the
head of the scan. On 2026-12-09 from 14:55Z they filled the whole page and the pump moved nothing.

When a move or settle raises `BatchPrivacyBlocked`, the pump now calls the store's
`defer_privacy_blocked_overflow(segment_id, now + window, now)`. It follows the record drainer's
privacy defer contract (`defer_privacy_blocked_record`, privacy ruling faf00e):

- fence-exempt **update** of the existing job document; a missing (purged) job is never created;
- writes `overflow_due_at` only, checked against `PRIVACY_DEFER_FIELDS` (now `available_at` and
  `overflow_due_at`, one field per defer) and failing closed on anything else;
- only a row the pump's scan reads now: `state == 'ready'`, `compute_decision.outcome == 'unattempted'`,
  numeric `overflow_due_at <= now`;
- rechecks the fence in its own transaction and writes only when it still refuses the owner.

The row keeps its state, outcome, stamp, ring links and every user field. The GPU still holds it and
erasure still owns it. It comes back to the scan when the window ends, and moves if the fence has lifted.
Any other error (contention, deadline, a transient store failure) leaves the row unchanged, as before.

A settle that raises now counts toward the stuck-page read of #27885, so blocked rows the pump cannot
move (outside the cohort, no vendor) no longer hold the page either.

## Flag

`RECORD_DRAIN_PRIVACY_DEFER_SECONDS` (default 900, 0 to 86400) is the window for both privacy defers.
Setting it to 0 turns both off: blocked rows stay due and #27885's page reads remain the only fallback.

## Verify after deploy

`event=batch_vendor_overflow_pump ... deferred=N` shows N > 0 once per blocked row and window, then
`deferred=0` with `rows_scanned` no longer including the blocked rows. `event=batch_vendor_overflow_move
outcome=error exception_type=BatchPrivacyBlocked` falls from about 24/s to about one per blocked row per
15 minutes.
