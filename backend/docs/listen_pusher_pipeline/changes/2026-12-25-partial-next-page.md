# 2026-12-25: a partial page with open units does not hold back the next page

- A partial recording is admitted page by page, and the next page waited until every unit of the current one had a result. A
  unit that is held can stay so for good, and the stored audio behind that page was then never transcribed.
- A page whose ledger settled as `partial` now lets the run continue. The run keeps the content id of the page in
  `partial_run.open_pages`. A page that is still `processing` holds the next one back as before.
- The run completes only when its last page and every open page are `completed`. Until then `applied_generation` does not move.
- **A unit belongs to one page for good.** An admitted page is in `coverage` as soon as the run goes past it, open or not. A new
  upload makes a new plan, takes the open pages over and plans only audio that no admitted page has. Before, a new upload
  planned the page the run waited for again as a whole: finished units and units still being transcribed were transcribed
  and charged twice, and every upload added another copy of each held unit.
  - No page can be admitted once an upload has restarted the run, so a result that arrives while the new plan is made
    changes nothing.
  - A held unit no longer gets a second attempt just because new sound arrived. It waits for its own release.
  - The page the run stands on is planned again as before only if its old plan or its receipt is gone.
- While the run waits, the receipts of all its open pages are renewed. A poll reads them in one transaction.
- `RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS` (default 2,560) limits the units admitted this way per day, for all recordings together.
  - One account gets at most a fifth of it, and always one page. The day begins at 02:00 UTC.
  - In its first hour nothing is admitted. The recordings whose audio waits longest are listed, as many as fit
    (`partial_run.waiting_since`, which a new upload does not reset). Then a page goes ahead when it fits behind all listed
    ones that wait longer. Seven hours after the start the list ends, so a recording that never came holds nobody back.
  - It is always 0 from the last day of a month until the 4th of the next, 02:00 UTC. The 72 hours after which a late page is
    free start again with a month (`LATE_SECONDS`), and a page let in on the last day may be charged after midnight.
  - The state is the `control` document `record_partial_next_page`: `{day, units, accounts, waiting}`, claimed in the
    transaction that moves the run. Accounts appear as the hash the jobs carry.
  - Pages that settle in order use none of it. `0` keeps pages strictly serial.
  - **An upload is no way around it.** The first page of a new plan holds the audio that waited, so it takes a turn like any
    other page (`partial_run.new_sound`). Sound that arrives when nothing waits goes in at once, one page of it.
  - A turn stays with the recording until its page is in (`partial_run.granted`), so that frequent uploads do not use up a
    day. It does not count while the limit is 0.
- **The way back is the limit 0, not a revert.** The code before this change does not know `open_pages`. It would end such a run
  with units still open and stop renewing the receipts of their pages.
- Roll out with the limit 0 and switch it on afterwards. During a rollout the code before this change may still end a run
  with a page open; the next upload repairs that.
- `omi_record_audio_partial_reruns_total` has two new outcomes: `next_page` and `daily_limit`. `receipt_expired` is now
  counted as soon as one open page has lost its receipt, also while others still have theirs. The alert
  `omi-record-partial-receipt-expired` reads it ([runbook](../../runbooks/record-partial-lost-receipt.md)). It needs the
  metric on the keep list of `cloud_run_gmp_backend_integration.yaml`, which the follow-up of the late-part rule adds.
