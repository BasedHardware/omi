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
  3. A plan that lapsed and came back is the same generation again. So a page with a unit that was ever held for minutes
     (`allowance_held_at`) is charged, and the coordinator's current mark must be older than 72 hours too. It began again at
     the return, which also covers units of an outside provider, which are never held.
- The intake of a page carries the first two as `record_partial_wait: {received_at, minutes_since, generation}`.
- A plan staged before this change has no arrival times. Its pages look them up once, when they are admitted, so recordings
  that already wait are treated like all others. If the listing fails, it is tried again on every poll for ten minutes
  (`partial_run.arrival_failed: {page, since}`). Then the page goes on and is charged.
- An allowance that cannot be read at the charge does not charge the page. The step fails and is tried again later.
- Marks start with this change. No page is free during the first 72 hours after it is live, nor in the first 72 hours of a month.
- What a page charged on time stays charged. If the rest settles after the limit, only the rest is free. If the owner runs
  out of minutes between two steps, only the rest is charged. Free seconds stay out of the live fair-use windows, like
  every late unit.
- Unchanged: the minutes check before transcription, complete recordings and uploads. `usage_committed_seconds` still holds the
  full speech of the page, `allowance_billed_seconds` what was charged.
- Two counters, both increased once per committed charge and without identities. Read them with `max_over_time`, not
  `increase`: an instance often has a single step, and `increase` leaves the first one of each series out. Production logs
  keep only a tenth of the info lines, so do not count from `event=batch_late_part_unbilled`.
  - Not charged: `omi_batch_late_part_unbilled_seconds_total`.
  - Charged for lack of proof: `omi_batch_late_part_charged_seconds_total{reason,plan}`. Minutes in the first week after this
    is live: `sum by (reason, plan) (max_over_time(omi_batch_late_part_charged_seconds_total[7d])) / 60`.
- `reason` for sound that arrived more than 72 hours ago:
  - `unproven`: the owner has minutes, but the mark is too young or belongs to another plan, credit or month. This is the
    most that should have been free. Leave out plans without a limit, which lose nothing.
  - `held_for_minutes`: a unit of the page waited for its owner's minutes. `no_minutes`: none were left (or could be read)
    when the page was admitted. `used_up`: none were left at the charge.
- `reason` for sound captured more than 72 hours ago whose arrival is unknown. Newer sound is not late and never counted:
  - `admitted_before`: the page was admitted before this change. This ends when those pages have settled.
  - `unknown_arrival`: the stored sound could not be listed or matched. Expected to be close to zero.
