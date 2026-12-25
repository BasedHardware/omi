# 2026-12-25: late parts of a partial recording are not charged

- A partial recording is admitted page by page. The units of a later page get a new `enqueued_at`, so a page that had waited
  for days was charged as speech received now.
- A page is late when its recording was received more than 72 hours (`LATE_SECONDS`) before the page is charged. The clock is
  `enqueued_at` of the recording named by the intake's `record_partial_parent`. A late page charges nothing
  (`ProjectionStore.late_part`), and like every late unit it stays out of the live fair-use windows.
- What a page charged on time stays charged. If the rest settles after the limit, only the rest is free.
- Unchanged: pages within 72 hours, pages whose recording is unknown, complete recordings and uploads.
  `usage_committed_seconds` still holds the full speech of the page, `allowance_billed_seconds` what was charged.
- Uncharged seconds per day: `sum(increase(omi_batch_late_part_unbilled_seconds_total[1d]))`. Each commit also logs
  `event=batch_late_part_unbilled seconds=<n>`, without identities.
