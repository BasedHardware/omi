# Batch cleanup runs on its own tick and skips legally held accounts (SCA-8001)

Follow-up to [2026-12-10-batch-cleanup-deletes-receipts.md](2026-12-10-batch-cleanup-deletes-receipts.md).
Read on ro-prod, 2026-12-15:

- **The pace was not delivered.** A cleanup pass may hand at most pace x (time since the last pass, at most one
  20 s tick) rows, and it ran only inside `Serving._maintain`, whose cycle takes 200-460 s. Over the 24 h to
  04:12Z cleanup deleted 1.78 rows/s at the default pace of 40/s, against about 29/s coming due, so the overdue
  backlog and the staging bucket kept growing (105.4M to 111.2M objects, 12-12 to 12-14).
- **The Forbidden deletes were a legal hold.** All 390 receipts cleanup had deferred after a `Forbidden` object
  delete belonged to one account under an active support legal hold. `hold place` sets a GCS temporary hold on
  the account's staging objects, so GCS refused the deletes; they counted as failed object deletes and tripped
  the release's 1% stop. Cleanup itself never read the hold, so objects staged after a placement had no
  protection until `hold place` ran again.

What changes:

- `utils/batch_pipeline/serving.py`: `_supervise_artifact_cleanup` runs a pass every 20 s
  (`CLEANUP_TICK_SECONDS`) on `sync_executor`, through `Serving.clean_artifacts`, under the same strict
  `artifact_cleanup` lease. Maintenance still calls it too; the lease and the pass's lock keep one pass at a
  time, and each pass's budget counts only the time since the previous one, so two callers never exceed the
  pace. The delivered rate becomes the `batch_cleanup_pace` rule's pace (default 40 rows/s) as far as one pass's
  throughput allows.
- `utils/batch_pipeline/retention.py`: after each page of due rows is read, and before any of its deletes
  start, the pass reads `legal_holds` (all documents: 15, all active, on 2026-12-15). For an owner under an active
  hold it re-dates the row a day on with `cleanup_hold=legal_hold` and
  no `expires_at`, sends no object delete and counts the row `held`. A pass that cannot read the holds, or finds
  more than 2,000, reads and deletes nothing (`mode=legal_holds_unknown`).

Reads: `omi_batch_pipeline_cleanup_reads_total{source="legal_holds"}`, the hold documents once per page with rows
(500 rows): 15/500 = 3% of row reads, about 104k a day at 40 rows/s and 765k at 295. Under Margin's 26.4M/day
the largest pace that fits becomes about 288 rows/s instead of 295; the release rule already sets the largest pace
that fits. A held account's rows cost one read and one write a day once the scan reaches them.

A hold placed while a page's deletes are running reaches the next page (seconds); `hold place` also puts a GCS
temporary hold on the account's existing staging objects.

Kill switches are unchanged: the rule at `{"rows_per_second": 0}` stops deletion within one pass;
`OMI_GUARDED_SCAN_LEGACY=artifact_cleanup` returns to one 100-row page a pass. Reverting this change returns
cleanup to the maintenance cycle.
