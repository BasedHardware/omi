# 2026-12-25: late parts of a partial recording are not charged

- A partial recording is admitted page by page. The units of a later page get a new `enqueued_at`, so a page that had waited
  for days was charged as speech received now.
- A page charges nothing (`ProjectionStore.late_part`) only if two facts held for more than 72 hours (`LATE_SECONDS`) up to the
  charge. Anything unproven is charged as before.
  1. Its very sound was stored here. The clock is the creation time of the stored object, on the storage server; the newest
     object of the page counts. The plan keeps it as `page_received_at`. The age of the recording plays no part, so sound
     uploaded today into an old recording is charged.
  2. The owner had minutes left. Nothing recorded that, so the coordinator now keeps a mark, `partial_run.minutes`:
     `{generation, since, checked_at}`. `generation` is the one of the allowance holds (plan, support credit, usage month).
     Usage only grows within a month, so the same generation with minutes left at the charge means they were left all the
     time. A new plan, credit or month starts the mark again. An open run checks it once an hour.
- The intake of a page carries both as `record_partial_wait: {since, generation}`. `since` is the later of the two.
- Marks start with this change. No page is free during the first 72 hours after it is live, nor in the first 72 hours of a month.
- What a page charged on time stays charged. If the rest settles after the limit, only the rest is free. If the owner runs
  out of minutes between two steps, only the rest is charged. A free page stays out of the live fair-use windows, like
  every late unit.
- Unchanged: the minutes check before transcription, complete recordings and uploads. `usage_committed_seconds` still holds the
  full speech of the page, `allowance_billed_seconds` what was charged.
- Uncharged seconds per day: `sum(increase(omi_batch_late_part_unbilled_seconds_total[1d]))`. Each commit also logs
  `event=batch_late_part_unbilled seconds=<n>`, without identities.
