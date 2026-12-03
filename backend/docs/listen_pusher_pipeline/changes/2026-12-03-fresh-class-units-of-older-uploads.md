# 2026-12-03: fresh class for the just-ended units of an older upload (flag `fresh_class_for_new_audio`)

Contract: [Fresh class for new audio](../../listen_pusher_pipeline.mdx#fresh-class-for-new-audio).

## Why

The rule promotes an upload when its age is at most 10 minutes, and the upload route counts that age from the
start of the upload's oldest file. A file longer than 10 minutes, or a file that ended seconds ago sent in one
request with older files, is therefore past the bar as a whole, and audio recorded seconds ago is queued as
recent.

Production, 2026-12-03 18:30-18:34 UTC (rule on for every account, GPU fleet at its replica ceiling, wait for a
first lease in the recent class: median 9 minutes, 90th percentile 53 minutes; fresh class: 1 s and 9 s). Of
3,863 phone-upload units whose own audio had ended at most 10 minutes before they were queued:

| Queued as | Units | Why |
|---|---|---|
| fresh (promoted) | 3,587 | whole upload inside the bar; 9 of them were back in the recent class after a requeue |
| recent | 104 | the upload's oldest file began more than 10 minutes earlier; the unit itself had ended 6-60 s earlier in most cases |
| recent | 105 | held by the compute allowance (never promoted, unchanged) |
| recent | 67 | vendor route (no GPU queue, unchanged) |

Several of the 104 were still waiting for a worker two and a half hours later.

## What changed

- `fresh_class.past_the_bar`, `fresh_class.ended_inside_bar` and `fresh_class.fresh_unit_priority`: for a
  backfill-lane upload admitted as recent whose age is known and past the bar, the rule and the pause are
  evaluated only when at least one unit's own audio ended inside the bar by the admission clock. An end after
  that clock, or a unit whose capture clock is flagged untrusted, is not inside the bar.
- `fresh_class.admit_served` passes the answer as `fresh_unit_priority`, only when there is one. The
  whole-upload decision is unchanged and is tried first; a paused whole-upload decision does not fall through.
- `database.batch_pipeline_intake.admit(..., fresh_unit_priority=)`: the units that ended inside the bar are
  enqueued with that class (`priority` 0, `admitted_priority` 1), the others as admitted. As with
  `service_priority`, it reaches the GPU ring only, a unit parked at admission is not promoted, and the
  promotion ends at the first requeue.
- `omi_batch_pipeline_sync_priority_assigned_total{rule="unit_end",priority="fresh"}` counts these units beside
  the tail promotion that already uses the label. A unit on the allowance-park path is counted in the class
  of its upload, as before.

Vendor-route uploads, automatic releases, repair re-drives and uploads held to be combined stay excluded. An
upload of unknown age (clamped or estimated capture clock) is never promoted. No new flag: the change follows
`fresh_class_for_new_audio` account by account, and an account outside the rule reads nothing more than before.

## Effect and cost

About 3% more units join the fresh ring at a peak (104 beside 3,587 in the sample). The pause limit is
unchanged, so the ring is bounded as before. Nothing is transcribed twice and no vendor call is added: the
same units are served by the same workers, earlier.

Two groups wait longer. The rule adds no capacity, so every unit of the recent and deep classes waits behind
the added fresh units, in proportion to that 3%. And a unit that is fresh without the rule shares the fresh
ring with the promoted ones, as the contract section says: the pause reserves nothing for it, so it can wait
behind up to the pause limit of promoted units, which now include these.

The older units of such an upload keep the recent class, so the newest minutes of a long file can be
transcribed before its first ones; the merge already commits fresh rows ahead of an owner's catch-up rows.

Rollback: revert this change, or deactivate the rule for the account.
