# 2026-12-01: one rule paces the serving scans for every account

## What changed

New Omi flag store rule `batch_scan_pace`, default off (no rule exists). It is the switch for everything in
the polling-to-push work that cannot be switched per account: a page of a serving scan holds rows of every
account, so its pace is one choice per process. The per-account part (commit wake, head-wait timer,
gone-head skip) stays under rule `commit_wake`.

The rule is read once per process, not per account, and counts as on only when it admits everyone: active,
at 100 %, nobody denied (`reliability_experiments.enabled_for_everyone`, `utils/batch_pipeline/push_pace.py`).
An allow list alone does not switch it. On, in every serving process:

1. **Projection sweep.** A pass of `Projector.sweep` (pending-page mode) reads three things: the newest
   commits (up to half the assignment page, from a random point inside the last
   `BATCH_PIPELINE_PROJECTION_RECENT_DISCOVERY_SECONDS`, default 120 s), the main cursor over every pending
   row oldest first, and the finish page (persisted and ready rows). The main cursor and the finish page
   are read at most once per 300 s (`push_pace.SCAN_PACE_SECONDS`). The newest-commits read still runs on
   every pass with the same half-page size, so a freshly committed row is offered exactly as before,
   whether or not its owner has a commit wake.
2. **Follow-up scan.** Where `BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS`
   ([pacing note](2026-11-26-followup-discovery-pacing.md)) is unset (every environment today), its
   periodic discovery read runs at most once per 300 s. Where the setting is set, the set value decides for
   that process and the rule does not: a positive value is the interval, and an explicit `0` reads every
   pass, which keeps that setting's own documented rollback working.
3. **Owed rows.** While that read is paced, rows a walk just wrote start their follow-ups without waiting
   for it ([owed rows note](2026-12-01-followup-owed-rows-through-a-paced-read.md)).

With the rule off (every environment today) nothing changes: every pass reads everything.

Details of the sweep's pace:

- A new process reads the stock on its first pass. The pace is process memory only.
- A paced pass repeats what the last stock read said about async receipts (`has_async_followups`), so the
  follow-up drain is scheduled no less often than before.
- The pace is ignored where the newest-commits read is off (window `0`, pagination off, a page too small
  for it) or the mixed page is in use, and a paced pass whose newest-commits query fails reads whole pages
  instead. A paced pass never reads nothing because of the pace.
- The pace is kept per process without a lock. One process runs its sweeps one after another; if two ever
  overlapped, both could read the stock once, which costs the reads the pace saves and nothing else.
- The main cursor keeps its place across paced passes. A paced process reads about six stock pages
  between 30-minute restarts where it read about ninety. Random starting points remain spread across
  the stock. Each process also resumes its own oldest-first cursor when that scan is selected again,
  so it can scan past a prefix wider than one pass. Process restarts reset these cursors.
- Counter `omi_batch_projection_stock_passes_total{outcome="read"|"paced"}` moves only while the rule is on.
- A serving pass runs on a worker thread and reads the rule directly; the follow-up scheduler runs on the
  event loop and answers from what was last learned (refreshed every 15 s on a worker thread), so a change
  of the rule reaches a process within that refresh.

## Why

Most rows on the sweep's pages are old stock: rows blocked for days behind a head that cannot move, and
receipts whose upload cannot close. Each serving process re-reads a page of each about once a minute, and
that re-reading is the larger part of this scan's database reads. New rows are found by the newest-commits
read, by the owner-chain walks and, for admitted owners, by the commit wake; the main cursor reaches a given
old row only once per wrap of the whole stock.

Why a rule of its own, and why it reads "everyone": the pace cannot follow the per-account rule, since one
page serves accounts on both sides of it. Folding it into `commit_wake` would make the scans change pace by
themselves when that rule reaches 100 %. A separate rule keeps the two decisions apart and gives each its
own rollback.

## Order of rollout

`commit_wake` for every account first, then this rule. A paced sweep leaves a new row's path as it is for
every account, but the old-stock read is the last safety net of an account without a wake (a row whose one
newest-commits offer failed waits for another process or for the stock read). The whole-chain suite runs
the harder order on purpose: scans paced while half the accounts have no wake, and those accounts are not
slower than in baseline.

## What gets slower, stated plainly

- A row that is older than the newest-commits window and that nothing else wakes (no chain walk, no
  targeted wake) is found by the main cursor or the finish page. The time until one of them reaches a
  given row grows in proportion to the pace divided by the pass period (about fifteen times at 300 s
  against a 20 s pass). Rows of that kind already wait for the stock to be covered today.
- A fresh row lands on that same path when the newest-commits read did not offer it: that read takes a
  random half page inside its window on every pass, so a pass can start after the row's commit, and if
  every pass inside its window does, the row waits out the window and is then found by the paced stock
  read. The wait is therefore up to one window plus the time the stock read takes to reach the row.
- When a serving process dies, the uploads whose follow-ups were in its memory close at another process's
  next paced read: up to one pace later. Their text is already in the conversation.

## Guard for the switch

After switching it on, compared with the hour before:

- `omi_batch_pipeline_commit_to_text_seconds{path="sweep"}`: its count share and upper percentiles must not
  rise;
- `omi_batch_projection_drain_oldest_age_seconds` must not grow;
- follow-up and completion p90 latency unchanged;
- `omi_firestore_billed_reads_by_origin_total` of origins `task:batch_pipeline_serving` and
  `task:batch_projection_followup` per instance should fall.

## Failure cases

| Case | What happens |
|---|---|
| Newest-commits query fails on a paced pass | That pass reads whole pages (main cursor and finish page included). |
| Process restart | The new process reads the stock on its first pass; on the event loop the rule reads off until first learned. |
| Flag store unreadable, rule absent, inactive, below 100 % or with a deny list | Off: every pass reads everything. |
| Newest-commits read switched off | The sweep's pace is ignored; every pass reads the stock. |

## Verification

- `tests/unit/test_batch_pipeline_projection_stock_pace.py`: which pages each pass reads with the rule off
  and on; a paced pass writes a fresh row; the main cursor keeps its place; follow-up scheduling is kept;
  fallbacks when the newest-commits read is off or fails; the per-account rule paces nothing.
- `tests/unit/test_reliability_experiments_switch.py`: when a rule admits everyone, on a thread and on an
  event loop.
- `tests/unit/test_batch_pipeline_followup_desync.py`, `test_batch_pipeline_owner_drain.py`: the follow-up
  read and the drain under the rule, the same as under the setting.
- Whole-chain emulator suite (see the PR): baseline, per-account rule only, and both rules, with accounts
  that have no wake in every arm.

## Rollback

Deactivate the rule, or lower it below 100 %. A process follows within the store's refresh (15 s). Nothing
durable is changed by the rule.
