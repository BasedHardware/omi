# 2026-12-01: commit wake made dependable and measured

## What changed

Rule `commit_wake` (default off, per account; `config/reliability_experiments.py`) already lets a GPU worker
tell the serving backend which owner it just committed for, so the result is written into the recording row
without waiting for the projection sweep. This change closes the two ways a wake was silently wasted and adds
the series that show whether the wake or the sweep carries the work. Contract:
[batch pipeline](../../listen_pusher_pipeline.mdx).

For admitted owners only:

- **Retry on a busy owner claim.** A wake's walk that finds the owner claimed by another walker (a sweep, a
  drain or another wake, on this instance or another) used to end there: nothing retried it, and the row
  waited for the next sweep. That walker may have read the log tail before the new commit landed. The walk is
  now tried again after 0.5, 1, 2 and 4 s, then left to the sweep. The waits are taken outside the
  coalescer's drain gate, so a waiting owner holds none of its four slots, and a wake that arrives during a
  wait is served by the retry (`utils/batch_pipeline/provider_drain.py` `retry_delays`, used only by the wake).
  A busy claim reaches the wake as one of two walk stops (`commit_wake.BUSY_STOPS`): `claim_busy` when the
  walk takes the claim once for all its rows (the owner drain on, as in production), and
  `blocked_projection_assignment_claim_busy` when the owner drain is switched off and the claim is taken for
  each row. Not covered: with the owner drain off and synchronous projection, a row that loses its claim ends
  the walk as `not_advanced`, the same stop as an unfinished multi-part row; that walk is not retried and
  the sweep writes the row.
- **Half a second of settle before the walk** (`commit_wake.SETTLE_SECONDS`, was 0). The worker's drain loop
  makes one more commit attempt for the owner right after the commit it reported, then goes on to its next
  pull; a walk that starts in the same instant writes the owner's rows under those transactions. Wakes for
  the same owner that arrive during the settle are served by the one walk that follows it.
- **Serving-side commits.** Commits made by the serving maintenance pass (ready discovery, the ready page, held
  owners) have no worker behind them, so no wake. For an admitted owner the pass now hands the owner to the
  in-process owner drain (`Serving.drain_owner_in_maintenance`), which starts when the pass ends.

For every owner (they record, they change nothing):

- `omi_batch_pipeline_commit_wake_total{outcome}` on the serving backend: `received`, `accepted`,
  `walk_started`, `walk_wrote`, `walk_empty`, `walk_stopped`, `walk_busy`, `walk_retried`, `walk_gave_up`,
  `walk_error`, `maintenance_commit`.
- `omi_batch_pipeline_commit_wake_start_seconds`: receipt of a wake to the start of its walk on a worker
  thread: the 0.5 s settle, then the wait for a drain slot and a thread.
- `omi_batch_pipeline_commit_wake_sender_total{outcome}` on the GPU worker: `queued`, `coalesced`, `sent`,
  `send_failed`, `dropped_full`. `sent` against `received` is what was lost in between.
- `omi_batch_pipeline_commit_to_text_seconds{path, cohort}` and
  `omi_batch_pipeline_ready_to_text_seconds{path, cohort}`: the result row's `committed_at`, and the job row's
  `ready_at`, to the speech written into the recording row. Observed with `capture_latency`, for the same
  units. `path` is what started the walk that wrote the row: `wake`, `provider` (vendor-route settle), `drain`
  (in-process owner drain), `sweep` (the periodic scan itself) or `other`. `cohort` is `on` when the rule
  admits the owner at the moment of the write. A vendor-route row settled while its `ready_at` stamp was
  switched off is timed from the settle instant on its provider intent, the ready time the ordered merge
  already uses for such rows.
- A wake's walk reads under its own Firestore origin, `task:batch_commit_wake` (it shared
  `task:provider_owner_drain` with the vendor route), so its reads per unit are a query, not an estimate.

## Why

The sweep is a page of result rows read by every serving instance on every tick. It is the largest single
source of Firestore reads on the batch path, and a committed result waits for it: a median of 11 s in quiet
hours and 26 s at the peak (sampled job and result rows, 2026-11-30). The wake removes the wait, but as
shipped it could not be trusted to carry the work: a wake that lost the claim race was dropped, there was no
count of wakes received or of what they did, and no series separated woken writes from swept ones. The sweep
cannot be slowed until those numbers exist.

## Reading the two cohorts

`cohort` is the rule's answer when the text is written, not when the result was committed. The result row
does not record whether its commit sent a wake, and adding that would mean a new stored field on every
result row for the sake of a comparison; it was left out.

- While the rule is unchanged the two moments give the same answer: admission depends only on the rule and
  the owner.
- After the rule is edited they can differ. A result committed before the edit and written after it is
  counted in the cohort the owner has at the write. For an owner the edit admitted, such results appear as
  `cohort="on"` on `path="sweep"` or `path="drain"` although no wake was sent for them, which reads as wakes
  that were lost. This holds however long ago the result was committed: an admitted owner's old results that
  waited behind a blocked head are counted the same way when they are finally written.
- The worker and the serving backend each hold their own copy of the rule and refresh it every 15 to 60 s.
  In that window one side can send a wake the other refuses, or send none for an owner the other already
  admits.

So compare `cohort="on"` with `cohort="off"`, and read the share of `path="wake"`, over a window that starts
a few minutes after the last edit of the rule, and expect a tail of old results on `sweep` for newly
admitted owners. The serving counters do not have this limit: `accepted` and the `walk_*` outcomes are
counted when a wake arrives.

## Local load test

Three serving processes on one Firestore emulator and one Redis, the real serving pass and the real
commit-wake route, production's batch settings for the service, and a worker stand-in that admits, completes
and commits synthetic 15 s units in order (3 a second, 60 accounts, 4 minutes) and calls the real hook after
each commit. Flag off against flag on, serving tick 20 s:

| | Flag off | Flag on |
|---|---|---|
| Commit to written, median | 11.2 s | 0.52 s |
| Commit to written, 90th percentile | 19.3 s | 0.53 s |
| Written within 1 s | 5% | 96% |
| Written by | sweep 90%, drain 10% | wake 96%, sweep 4% |
| Written to upload closed, median | 1.6 s | 0.07 s |
| Serving reads per unit | 194 | 138 (-29%) |

With no settle delay the median was 0.03 s and serving-side transaction retries were about twice the
flag-off level; with 0.5 s they were about a quarter above it. A few transactions ran out of retries in the
flag-on runs with and without the delay and none in the flag-off runs; the emulator locks more coarsely than
production, so this is a direction to watch (`walk_error`, and the existing transaction-attempt counters),
not a size.

The read figure does not carry over to production as it stands. The emulator held no old unfinished rows, so
once the wake wrote every new row the sweep's pages came back empty and cost almost nothing, at a 20 s tick
and at a 60 s tick alike (137 reads per unit). In production the sweep's pages are filled by old rows it
cannot finish, whoever writes the new ones, so the wake alone is not expected to lower sweep reads there;
that needs the sweep slowed or narrowed afterwards, which this change makes measurable and does not do. A
rougher run with old unfinished rows seeded agreed: about 6% fewer reads per row written with the wake at a
20 s tick, about 31% with the tick at 60 s as well. The stand-in commits in order, so the head wait of the
ordered merge plays no part in these numbers.

## Failure cases

| Case | What happens | How it shows |
|---|---|---|
| Wake lost (send failure, full worker queue, serving instance stopped with the wake in memory) | Nothing retries; the sweep writes the row | worker `sent` above serving `received`; `cohort="on"` rows on `path="sweep"` |
| Duplicate wake | One walker per owner: the second folds into at most one more walk in the same process, or meets the claim on another instance and retries. The assignment transaction's fences write each row once | `walk_empty` |
| Busy owner claim | Retried after waits of 0.5, 1, 2 and 4 s, then the sweep | `walk_busy`, `walk_retried`, `walk_gave_up` |
| Wake ahead of the row | Cannot happen: the hook runs after the commit transaction returned and Firestore reads are strongly consistent | (a walk that finds nothing is `walk_empty`) |
| Instance restart | Wakes in memory are lost; no durable state existed to repair; the sweep writes the rows | as "wake lost" |

## Cost and rollback

No setting is added. For owners outside the rule nothing changes but the new series (per serving
instance 11 counter series, one unlabelled histogram and two histograms of 10 label sets each; per worker
process 5 counter series), all
under the existing `omi_batch_pipeline_.*` keep rules. For admitted owners a busy claim costs up to four more
claim attempts (one Redis `SET NX` each; a retry that gets the claim costs one walk), and a woken write
starts 0.5 s later than before. Rollback: deactivate
the rule; the retry and the maintenance hand-over are reachable only through it. The sweep is untouched and
remains the safety net.
