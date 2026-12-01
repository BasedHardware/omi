# 2026-12-01: the projection sweep can pace its reads of old stock

## What changed

New setting `BATCH_PIPELINE_PROJECTION_STOCK_DISCOVERY_INTERVAL_SECONDS` (default `0`, not set anywhere,
range 0-900).

A pass of the projection sweep (`Projector.sweep`, pending-page mode) reads three things:

1. the newest commits: up to half the assignment page, from a random point inside the last
   `BATCH_PIPELINE_PROJECTION_RECENT_DISCOVERY_SECONDS` (default 120 s);
2. the main cursor: the rest of the assignment page, walking every pending row oldest first;
3. the finish page: persisted and ready rows.

With the setting above zero, one serving process reads 2 and 3 at most once per interval. Read 1 still runs
on every pass, with the same half-page size, so a freshly committed row is offered exactly as before,
whether or not a commit wake exists for its owner.

With the setting at `0` (every environment today) nothing changes: every pass reads all three.

Details:

- A new process reads the stock on its first pass. The pace is process memory only.
- A paced pass repeats what the last stock read said about async receipts (`has_async_followups`), so
  the follow-up drain is scheduled no less often than before. Its own pace stays
  `BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS`.
- The pace is ignored where read 1 is off (window `0`, pagination off) or the mixed page is in use, and a
  paced pass whose newest-commits query fails reads whole pages instead. A paced pass never reads nothing
  because of the pace.
- The main cursor keeps its place across paced passes. Its 30-minute restart rule is unchanged.
- Counter `omi_batch_projection_stock_passes_total{outcome="read"|"paced"}` moves only while the setting
  is above zero.

## Why

Most rows on the sweep's pages are old stock: rows blocked for days behind a head that cannot move, and
receipts whose upload cannot close. Each serving process re-reads a page of each about once a minute, and
that re-reading is the larger part of this scan's database reads. New rows are found by read 1, by the
owner-chain walks and, for admitted owners, by the commit wake; the main cursor reaches a given old row
only once per wrap of the whole stock.

A single pace for the whole sweep would also slow read 1 and so delay every owner whose rows have no wake.
Pacing only the stock reads keeps the path of a new row as it is and makes the re-reading of old rows
rarer.

## What gets slower, stated plainly

A row that is older than the newest-commits window and that nothing else wakes (no chain walk, no targeted
wake) is found by the main cursor or the finish page. Their wrap time grows in proportion to the interval
divided by the pass period. Rows of that kind are already waiting for a wrap of the whole stock today. Keep
the newest-commits window at least as long as the longest ordinary write delay before raising the interval,
and read the guard below.

## Guard for a trial

Set it on one serving revision first. Compare with the unset revisions:

- `omi_batch_pipeline_commit_to_text_seconds{path="sweep"}`: its count share and upper percentiles must not
  rise;
- `omi_batch_projection_drain_oldest_age_seconds` must not grow;
- `omi_firestore_billed_reads_by_origin_total{origin="task:batch_pipeline_serving"}` per instance should
  fall.

## Failure cases

| Case | What happens |
|---|---|
| Newest-commits query fails on a paced pass | That pass reads whole pages (main cursor and finish page included). |
| Process restart | The new process reads the stock on its first pass. |
| Setting malformed or out of range | Treated as `0`. |
| Newest-commits read switched off | The pace is ignored; every pass reads the stock. |

## Verification

- `tests/unit/test_batch_pipeline_projection_stock_pace.py`: which pages each pass reads at interval 0 and
  above; a paced pass writes a fresh row; the main cursor keeps its place; follow-up scheduling is kept;
  fallbacks when the newest-commits read is off or fails; setting bounds.
- Whole-chain emulator suite (see the PR): baseline against paced, with accounts that have no wake.

## Rollback

Set the interval to `'0'` explicitly. Nothing durable is changed by the setting.
