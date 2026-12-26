# 2026-12-25: late parts of a partial recording are not charged

- A partial recording is admitted page by page. The units of a later page get a new `enqueued_at`, so a page that had waited
  for days was charged as speech received now.
- A page charges nothing (`ProjectionStore.late_part`) only if two facts held for more than 72 hours (`LATE_SECONDS`) up to the
  charge. Anything unproven is charged as before.
  1. Its very sound was stored here. The clock is the creation time of the stored object, on the storage server; the newest
     object of the page counts. The plan keeps it as `page_received_at`. The age of the recording plays no part, so sound
     uploaded today into an old recording is charged.
  2. The coordinator has an unbroken series of hourly checks showing minutes left. The first check resolves the allowance.
     Usage only grows within the month, so later checks compare the effective plan, status, period end, support credit
     and usage month. A change requires a fresh allowance check. Changing only `cancel_at_period_end` leaves the proof intact.
     Billing checks the current allowance and the coordinator again. An unreadable allowance at billing incurs the
     ordinary charge, as does a unit ever held for minutes.
- `partial_run.minutes` tracks the start (`since`), the last successful proof (`proven_at`) and the last attempt
  (`checked_at`). Claiming a poll leaves only the attempt in storage until the claimant publishes a successful result.
  A failed owner read, failed inventory listing or lost claim therefore breaks continuity immediately.
  `MINUTES_PROOF_LIMIT` is twice the hourly interval. This allows scheduling delays but excludes a whole missed poll.
  At two hours or more since success, polling, wake, verified retry commit and billing reject the old proof.
  A retry reservation still blocks inventory until verified commit, even after its lease expires.
- Retirement drops the proof. After wake, time counts from the next successful check. The page's `record_partial_wait`
  stores `received_at`, `minutes_since` and `generation`. An unanswered first check records `unavailable_at` instead
  of a generation. Only a new series starting after that attempt and lasting **more than** 72 hours can qualify it.
  Confirmed exhaustion at admission still disqualifies the page.
- **Known limit.** Hourly sampling cannot detect a lapse that begins and ends between two successful checks if the
  same plan returns and no unit was held. Such a page can be free. There is no entitlement change history here.
- A plan staged before this change has no arrival times. Its pages look them up once, when they are admitted, so recordings
  that already wait are treated like all others. If the listing fails, the page goes on and is charged.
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
  - `unproven`: the owner has minutes, but proof is broken, too young or for another plan, credit or month. This is the
    most that should have been free. Leave out plans without a limit, which lose nothing.
  - `held_for_minutes`: a unit of the page waited for its owner's minutes. `no_minutes`: none were left at admission, or
    there was no recorded attempt. `used_up`: none were left at the charge.
- `reason` for sound captured more than 72 hours ago whose arrival is unknown. Newer sound is not late and never counted:
  - `admitted_before`: the page was admitted before this change. This ends when those pages have settled.
  - `unknown_arrival`: the stored sound could not be listed or matched. Expected to be close to zero.
