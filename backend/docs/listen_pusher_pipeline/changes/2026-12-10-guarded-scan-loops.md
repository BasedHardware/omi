# Bounded scan loops read past rows that raise or stay (SCA-7909)

Eight maintenance loops read the oldest due rows a page at a time with no cursor. One row that raised, or a
page of rows the loop left due, sat at the head and every later pass stopped there. That is BasedHardware/omi#27881
(overflow pump) and the batch cleanup outage from 2026-12-02: `reap_one` raised `KeyError` on a cleaned
`results` receipt with no `uri`, and cleanup shared its `try`.

All eight now use `backend/database/guarded_scan.py`:

- Every row runs in its own `try`. An error is counted and logged with the loop name and exception type only.
- A pass reads the next page while a page was full and fewer than a page of rows left the scan, up to the
  loop's page bound. A pass whose rows progress reads one page, as before.
- A process-local cursor resumes the next pass after the rows that stayed. A short page resets it to the head.
- Kill switch: `OMI_GUARDED_SCAN_LEGACY=<loop,...|all>` returns a loop to one page from the head with no cursor.

| Loop | Where | Page bound |
| --- | --- | --- |
| `staging_reaper` | `database/batch_pipeline_staging.py` | 2 x 100 |
| `artifact_cleanup` | `utils/batch_pipeline/retention.py` | 3 x 100 |
| `vendor_overflow_pump` | `utils/batch_pipeline/overflow_pump.py` | 4 x 100 (was 8 with no cursor); rows that moved, settled or were privacy-deferred (#27965) do not end the pass early |
| `batch_retry_recovery`, `batch_lease_recovery` | `utils/batch_pipeline/scheduler.py` | 2 x 100; hints guarded |
| `record_recovery_promotion` | `database/batch_pipeline_store.py` | 2 x 100 |
| `record_seal_sweeper` | `utils/batch_pipeline/record_seal_sweeper.py` | 4 x discovery limit per run; cursor kept in `{namespace}_control/record_seal_sweeper_cursor` across runs |
| `account_deletion_reconcile` | `services/users/account_deletion.py`, `database/users.py` | fair share per status; a full lane rotates past the last record it handed out (process-local) |
| `summary_auto_retry`, `final_pass_retry` | `utils/conversations/` | 4 x 25; 3 x 100 |

Data fixes that are not behind the kill switch:

- The reaper retires the reservation of a receipt with no `uri` without reading its job.
- The reaper and cleanup have separate error handling in `serving._maintain`.

Cleanup writes the same fields to a receipt as before, at the same rate. A failed object delete leaves the
receipt unchanged and due. Deleting the receipt with its object, and the drain rate, are SCA-8001.

Progress metrics: `omi_scan_loop_rows_total{loop,outcome}`, `omi_scan_loop_last_pass_timestamp_seconds{loop}`,
`omi_scan_loop_last_progress_timestamp_seconds{loop}` and `omi_scan_loop_saturated_passes_total{loop}` (a paging
pass that left due rows unread). Each pass also logs one `event=scan_loop_pass` line.

The read-only backlog count (`scripts/batch_cleanup_backlog_count.py`, ro-prod, 2026-12-10T00:05Z) found
78.9M cleanup-due and 50.2M reaper-due artifact receipts, growing by about 2-3M a day since 2026-11-04. At their
previous rate (100 rows per 20 s leader pass) neither loop can drain that, so their throughput is a separate
decision (SCA-7909).
