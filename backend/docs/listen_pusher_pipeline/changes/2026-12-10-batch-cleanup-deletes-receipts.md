# Batch cleanup deletes the receipt with the object, at a set pace (SCA-8001)

Finished batch audio and result objects are due for deletion 24 hours after a segment completes. Cleanup
stopped on about 2026-11-04 (SCA-7909) and, at 100 rows per 20 s pass, could not keep up with about 2.5M rows a
day coming due. On 2026-12-10 (ro-prod) 78,860,776 receipt rows were overdue and the staging bucket held
93,750,297 objects (33.475 TB).

What changes, in `backend/utils/batch_pipeline/retention.py` (`cleanup_completed_artifacts`):

- **Row delete.** Cleanup deletes the object first and then its receipt row, for every row. It no longer
  rewrites the row into a 45-day receipt (`uri`, `cleanup_after` and `cleanup_hold` removed, `expires_at` set).
  Rows with `erasure_requested` or `shadow` were already deleted this way. A row whose delete fails is read
  again by id on the next pass; its object is already gone, the delete finds nothing, and the row goes.
- **Late privacy sweeps keep their receipts.** A late privacy sweep (`database/batch_privacy_late_sweeps.py`)
  erases an owner's Postgres copy only when it finds a matching receipt, and deletes that receipt when it runs.
  So cleanup still deletes the object but keeps the row as before (the 45-day receipt without `uri` and
  `cleanup_after`, `outcome=kept`; also an `erasure_requested` receipt that an owner purge kept for a pending
  upload) unless an owner read proves that no sweep can still need it. A sweep matches a receipt only if its
  policy commit falls inside the receipt's reservation window (`write_pending_until`, carried as
  `late_erasure_pending_until`; an account wipe purges the Postgres copy without a receipt). Every sweep row is
  written by that commit, or as a receipt retry beside a live row of the same owner; redrive only updates rows,
  and a row goes only when its sweep is done. So a read of the queue's owner ids (`uid` only) that started after
  the window closed saw every sweep that can still need the receipt. Cleanup deletes a receipt only when its owner
  is absent from such a read. When the read in use started before the window closed (less a 60 s clock margin),
  the row and its object wait (`outcome=waiting`): `cleanup_after` moves 12 minutes past the window's end, by when
  the read in use started after it, and that read decides. A window end that is not a timestamp keeps the receipt.
  This orders the delete against sweep enqueue and redrive with no extra read or write per deleted row; a waiting
  row (in practice an `erasure_requested` receipt due at its window's end) costs one re-date and one more read. The owner ids are read at most every 10 minutes: 1,085 rows on ro-prod 2026-12-11T17:04Z, about
  156k reads a day, at most 720,144 at the 5,000-row cap. A queue above 5,000 rows, or one that cannot be read,
  keeps every receipt.
- **Unchanged checks.** A missing `uri` or an owner mismatch flags the row (`cleanup_error`) instead of
  deleting anything; `cleanup_hold_reason` holds incident-window audio for an hour at a time; rows without
  `capture_at` or `duration_seconds` read their job; a failed object delete moves `cleanup_after` an hour on.
- **Pace.** Rule `batch_cleanup_pace` (Omi flag store, read on every maintenance tick) sets rows per second for
  the fleet. Absent: 40, which keeps pace with inflow (about 29 a second) with a third to spare. A payload
  `{"rows_per_second": N}` takes 0 to 40, and 0 stops cleanup within one pass. A higher pace, up to 400, needs
  `"until": "<UTC>"` at most 14 days ahead and ends on that date by itself. Reader:
  `backend/utils/batch_pipeline/cleanup_pace.py`.
- **Throughput.** A pass may hand pace x seconds since its last pass (at most one 20 s tick, so a slow pass never enlarges the next one and the rest of `Serving._maintain` keeps its cadence) rows, reads pages of up to
  500 rows, runs object deletes 48 at a time on `storage_executor` (one attempt, 10 s bound each, on one shared
  storage client), and deletes rows in batches of up to 500.
- **Time bound.** A pass starts no object delete after 20 s, nor once its lease has less than 20 s left (a
  worker that reaches a row later leaves it for the next pass, `outcome=late`). An object delete is one 10 s
  attempt and each row commit 5 s, so every delete a pass makes ends within 20 s of its last start: the pass
  ends within about 40 s, and before its lease can lapse.
- **Moving lower bound.** The scan never starts at the head of `cleanup_after`: Firestore keeps the index
  entries of deleted rows for the database's version retention (7 days with point-in-time recovery on
  `omi-uc1`), and a scan from the head would step over every row cleanup deleted in that time. A pass resumes
  after the last row the previous one handed. A pass that reaches the end of the due rows starts the next one
  2 minutes before its last row. The bound and the ids of rows that stayed due (up to 1,000, read again by
  id on the next pass) are checkpointed in the `control` row `artifact_cleanup` after each pass, so a new
  leader or a restarted process resumes there. When that list is full, the bound stays before the first row
  it could not take, so the next pass reads that row again (`outcome=overflow`).
- **One deleter.** Cleanup runs in the serving maintenance pass only while this process holds the strict,
  fail-closed lease `artifact_cleanup` (60 s TTL, renewed each tick once less than half is left), also for an
  explicit `POST /v2/batch-pipeline/reconcile` and when the advisory maintenance lease is off or failing open.
  One pass at a time per process. A pass runs under the lease token it started with and checks the lease again
  before every page. Another replica takes the lease only after it lapses, and the old holder's deletes end
  20 s before that, so two passes never run at once. The new holder's first pass counts 20 s of pace, which
  that gap covers, so the fleet stays within the pace across a handover. The checkpoint write reads the lease
  row in the same transaction and is refused unless holder and token still match and it has not lapsed, so a
  stale pass (one that stalled past its lease) publishes neither its bound nor its retry list. It drops its
  in-memory scan, and a process that leads again with a new token reloads the checkpoint first.
- **Coalescing.** Reattaching an already completed original no longer dates `cleanup_after` before the
  clock, so no writer puts a row behind the bound.

Readers of a missing receipt:

- Source reuse (`database/batch_pipeline_source_reuse.py`) refuses to reuse an original whose receipt is gone,
  as it refused a cleaned one. Accepted: reuse totals about 547 events a day.
- The final pass (`database/batch_final_pass.py` `load_reference`) reports `skipped_expired`
  (`artifact_cleaned`) for a missing receipt once completion armed retention (the result's `expires_at`), not
  `failed_incomplete_coverage`.
- `scripts/reconcile_batch_privacy_migration_epoch.py` treats a missing target receipt after a valid source
  receipt as proof of cleanup (`receipt_deleted_after_cleanup`).

Metrics: `omi_batch_pipeline_cleanup_rows_total{outcome=deleted|kept|held|parked|deferred|retry|overflow|late|waiting}`, `omi_batch_pipeline_cleanup_reads_total{source}`,
`omi_batch_pipeline_cleanup_objects_total{outcome=deleted|gone|failed}`,
`omi_batch_pipeline_cleanup_pace_rows_per_second{source}`, and the guarded-scan series for
`loop="artifact_cleanup"` (now kept by the backend-integration scrape rule too). Each pass logs one `event=scan_loop_pass loop=artifact_cleanup` line with the pace,
budget and counts; no owner ids or URIs.

Kill switches: the rule at `{"rows_per_second": 0}`; `OMI_GUARDED_SCAN_LEGACY=artifact_cleanup` returns to the
previous shape, one 100-row page from the head a pass with no bound, retry list or checkpoint write (a head read
steps over every row deleted in the retention window, so it is slow after a drain). Deleted objects and rows
cannot be restored.
