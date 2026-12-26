# 2026-12-25: a partial page with open units does not hold back the next page

- A partial recording is admitted page by page, and the next page waited until every unit of the current one had a result. A
  unit that is held can stay so for good, and the stored audio behind that page was then never transcribed.
- A page whose ledger settled as `partial` now lets the run continue. The run lists the page in `partial_run.open_pages`. A page
  that is still `processing` holds the next one back as before, so at most one page per recording is being transcribed.
- The run completes only when its last page and every open page are `completed`. Until then `applied_generation` does not move,
  and an open page is not in `coverage`.
- A new upload starts a new plan. It leaves out the units that already finished on an open page or on the page the run waited
  for (`processed_segment_ids` of the page's ledger). Before, that page was transcribed and charged again as a whole. Units
  without a result are planned again. If the old plan is gone, everything is planned again as before.
- While the run waits, the receipts of all its open pages are renewed.
- `RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS` (default 2,560) limits the units admitted this way per UTC day, for all recordings
  together. The counter is the `control` document `record_partial_next_page`, claimed in the transaction that moves the run.
  The first page of a day always fits. Pages that settle in order use none of it. `0` keeps pages strictly serial.
- `omi_record_audio_partial_reruns_total` has two new outcomes: `next_page` and `daily_limit`.
