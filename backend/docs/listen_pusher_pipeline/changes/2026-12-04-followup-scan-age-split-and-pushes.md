# Follow-up scan split by age, and two follow-up pushes

Two changes to the batch pipeline's follow-up step on the serving backend (`backend-integration`), each
behind its own rule, both off. Off is today's behaviour.

## Why

The follow-up discovery read (`ProjectionFollowups.discover`) is one cursor over every unfinished row
(`projection_state` in `persisted`, `ready`), run by every serving process on every pass. Almost all of
those rows belong to uploads that cannot close yet, so the read is the largest fixed cost of the step, and
it is also the only backstop for a follow-up that a process lost. Pacing it
(`push_pace.followup_interval_seconds`) cuts the cost and stretches the backstop by the same factor. The
two jobs are split here: the paced cursor keeps covering old rows, and a small read covers rows committed
in the last quarter hour, which is where a lost follow-up is.

## Change 1: a read of recent commits (rule `batch_followup_recent_read`)

`utils/batch_pipeline/projection_followup_recent.py`. One switch for every account, read like
`batch_scan_pace` (`reliability_experiments.enabled_for_everyone`: active, at 100 %, nobody denied).

- Covers rows whose `committed_at` is between 90 s and 15 min old
  (`RECENT_MIN_AGE_SECONDS`, `RECENT_MAX_AGE_SECONDS`). A row younger than 90 s still has the in-process
  follow-up the walk that wrote it started; a row older than 15 min belongs to the paced cursor.
- Runs on one process: the serving maintenance leader, the process whose periodic pass already holds the
  `serving-maintenance` lease. Every other process counts `follower` and reads nothing. The lease fails
  open for maintenance (a lease error lets every process run it); this read fails closed: with leases
  switched off, erroring or not held it does not run, and the paced cursor is then the only backstop, as
  today.
- Laps over the window, oldest first, at most two pages of 100 rows a pass and at least 10 s apart. A lap
  ends at the 90 s edge or on a short page, and the next starts again from 15 min ago, so a row whose text
  was written late in the window is still met. A row is offered once. A row whose attempt ended in `retry`
  or `timeout` is offered again on the next lap, and a row whose attempt met another process's claim
  (`claim_busy`) is offered again half a claim lease later (150 s), three offers in all: the third comes a
  whole lease after the first, when the claim of a process that died holding it has expired. `incomplete`,
  `completed` and every other answer end the row for this read.
- Offered rows wait in a queue of their own and start through the same four slots and the same attempt
  path (`run_attempt`), labelled `source="recent"`: behind every row a wake or a walk of this process named
  (targeted, owed, retried), ahead of the rows the paced cursor discovered.
- A new leader starts from now minus the window and remembers nothing, so it offers the window once more.
  A row offered twice costs one attempt; a window that nobody read would be a lost follow-up.
- The query is `projection_page` unchanged (`projection_state in (...)`, ordered by `committed_at`,
  `__name__`, started at a commit stamp): the shape and index the cursor already uses. The upper edge is
  applied to the page in memory.
- The durable due clock (`projection_followup_due_at`, `FollowupClock`) is not used.

Capacity assumption: one process attempts every row that is still unfinished 90 s after its commit. In
production most rows close within seconds through the in-process follow-up, and the rest are mostly rows
of uploads still arriving, whose attempt answers `incomplete` after a few reads. If the leader cannot
keep up, rows leave the window unoffered and the paced cursor finds them, which is today's path at the
paced interval; `omi_batch_pipeline_followup_recent_offer_age_seconds` shows it (offers near 15 min).

## Change 2: two pushes (rule `batch_followup_push`, per account)

`utils/batch_pipeline/followup_push.py`. Its own per-account rule, apart from `commit_wake`, which already
admits production accounts.

- **Source follow-up.** A walk that stops on a duplicate unit because its source row is not `ready`
  (`SourceReuseUnavailable('canonical source result not ready')`, counted `alias_wait`) names that source
  row. When the walk returns, the process starts a targeted follow-up attempt on it at once. Bounds: one
  request per row per 30 s, three per row per 10 min, a table of 4,096 rows.
- **Owner walk.** When a follow-up attempt brings such an awaited row to `ready` or closes its upload, the
  process asks for one walk of that owner (`request_drain`), so the duplicate and every unit behind it are
  written without waiting for a sweep pass. A `claim_busy` answer asks for the walk 3 s later; an upload
  that closes while units of the owner still wait gets one more walk, three in all per row.
- No ping-pong: a walk can ask for a follow-up only of a row it stopped on, and a follow-up asks for a walk
  only once per awaited row. With the rule off for the account both are counted `rule_off` and nothing is
  requested.

## Metrics

Collected for every account whether a rule is on or off:

- `omi_batch_pipeline_projection_followup_outcomes_by_source_total` and
  `omi_batch_pipeline_text_to_closed_seconds` gain `source="recent"`.
- `omi_batch_pipeline_followup_recent_reads_total{outcome}` (`read`, `lap`, `follower`, `error`),
  `omi_batch_pipeline_followup_recent_rows_total{outcome}` (`offered`, `reoffered`, `known`, `young`,
  `unstamped`, `sync_owned`, `queued`), `omi_batch_pipeline_followup_recent_offer_age_seconds`.
- `omi_batch_pipeline_followup_push_total{push, outcome}`: `push` is `source_followup` or `owner_walk`;
  `outcome` is `requested`, `delayed`, `coalesced`, `capped`, `rule_off`, `unavailable`, `error`.

## Rollout and rollback

Intended order: `batch_followup_push` for test accounts, then `batch_followup_recent_read` for everyone,
then the follow-up pace. Each rule switches off in the flag store with no deploy; nothing either one does
is durable, so off restores today's reads and requests on the next pass.

## Evidence

Unit tests: `tests/unit/test_batch_pipeline_followup_recent.py`,
`tests/unit/test_batch_pipeline_followup_push.py`.

Whole chain, off against on: `python -m testing.batch_push_chain.followup_study run --mode real`
(`testing/batch_push_chain/followup_study.py` describes the arms and phases). Three arms, each with
5,130 old unfinished rows and four serving processes at production durations: A today (discovery read on
every pass), B the 300 s pace alone, C the 300 s pace with both rules on. Run of 2026-12-04:

- Quiet reads of the follow-up step fell from 20,863 a minute (A) to 1,284 (C); all reads from 29,966 to
  8,468, against 8,986 for the pace alone. Writes were the same in all three arms.
- A follower, and then the maintenance leader, was killed while holding follow-ups in memory. Arm C
  closed every upload 84 to 86 s after the kill, the age at which the read first offers a row. Arm A
  took 255 s and 322 s, one lap of its cursor over that stock. Arm B closed none within 25 minutes.
- A duplicate waiting on its source was written about 3 s after its commit with the pushes, 240 s
  without; the walk stopped on it 3 times against 263.
- Commit to first text and text to closed under healthy load were the same within a second or two.

Not covered by the whole chain: a process killed inside an attempt, while it holds the row's claim. The
re-offer half a claim lease later is covered by a unit test only.
