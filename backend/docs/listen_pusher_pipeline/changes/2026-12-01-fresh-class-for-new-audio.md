# 2026-12-01: fresh class for new audio (flag `fresh_class_for_new_audio`, default off)

Contract: [Fresh class for new audio](../../listen_pusher_pipeline.mdx#fresh-class-for-new-audio).

## Why

At the weekday peak of 2026-11-30, 97% of just-recorded phone uploads were filed in the `backfill` sync lane
(`reason=unbound_capture_time`: no server capture proof) and so queued as RECENT. Of the phone-upload units under
10 minutes old in that peak, 0.1% had the fresh class. Wait from admission to the first GPU lease, same hours:

| Group | p50 | p90 |
|---|---|---|
| New phone upload, queued as recent | 154 s | 20 min |
| New phone upload, fresh class | 6 s | 13 s |
| Upload more than 10 min late, queued as recent | 15 min | 2 h |

In quiet hours both classes wait 3-4 s. Units under 10 minutes old are 65-80% of GPU-route units in every hour.

## What changed

- `utils/batch_pipeline/fresh_class.py` (new): the rule, the pause gate and the decision counter.
- `Scheduler.enqueue_in_transaction(..., service_priority=)`: a class ahead of the item's own becomes the row's
  `priority`, with the item's class kept as `admitted_priority`. A unit parked at admission is not promoted.
- `scheduler._append`: a row whose `admitted_priority` is behind its `priority` rejoins a ring at its admitted
  class. Rows that were lowered by age (`admitted_priority` ahead of `priority`) are untouched.
- `database.batch_pipeline_intake.admit(..., service_priority=)`: passed to the GPU ring only, never to a
  provider-stage enqueue.
- `utils/batch_pipeline/intake.py`: the admission call goes through `fresh_class.admit_served`, which decides on
  the worker thread that already runs the admission transaction (the upload function is at the type checker's
  complexity limit and gains no branch). Vendor-route uploads, automatic
  releases, repair re-drives and uploads that were held to be combined (their recorded age is from before the
  hold) are left out.
- `omi_batch_pipeline_admitted_to_text_seconds` gains the label `served` (`fresh`, `recent`, `deep`, `promoted`)
  for every account. A promoted unit whose promotion ended at a retry stays `promoted`, so its slow tail is not
  moved into the series it is compared with. A query on this histogram without `sum by` now returns one series
  per class.
- `testing/pipeline_sim/new_audio_wait.py` and `python -m testing.pipeline_sim new-audio-wait`: the same
  workload with the rule off and on, on the real admission, scheduler and pump.

No row changes and no count is read for an account outside the rule; a qualifying upload of such an account
costs one flag evaluation from the in-process snapshot, on the admission thread. The scheduler and the GPU
workers never use the rule to pick work: they lease whatever class the row carries. The rule is still
evaluated where every registered rollout is: for the `rollout` label of the latency histograms, by the process
that writes a transcript into its conversation (`capture_latency.rollout_cohort`), and when a process refreshes
an account's rollout answers together (`utils/reliability_flags.py`). Neither changes the queue.

## Before the first rule

Rows rejoin a ring in the serving services and in the GPU workers (the pump's recover pass and the
stale-merge-head requeue). "A promotion ends at the first requeue" therefore holds only once every one of
them, the GPU worker image included, runs this build. On an older build, or after a worker rollback while the
rule is on, a retried promoted unit keeps the fresh class; queues and rings stay consistent either way.

## Why the admitted class is kept

`database/batch_pipeline_projection.py` picks the fair-use meter (`sync_fresh` counts against the live rolling
meter and its hard caps, `sync_backfill` does not) and the enrichment queue binding from
`admitted_priority`, falling back to `priority`. Setting `priority_for` alone to FRESH would have moved both.
Compute admission already reads the sync lane.

## Limits

- It reorders the queue; it adds no capacity. With every account admitted, the fresh ring would have carried
  69-92% of the fleet's capacity through the 2026-11-30 peak, and audio that arrived more than
  10 minutes late would have been served from the rest: in the tightest hours at under a third of its arrival
  rate, in the others at or above it (hourly queue model on sampled arrivals, not a trial). On a day with fewer pods the fresh ring itself would queue; the pause then keeps it short and the
  uploads that are not promoted wait as they do today.
- The pause limit (600 waiting units, about 30 s of fleet work at that peak) is derived, not trialled. A new
  process starts with the pause open, and a count that hangs is trusted for one more window before the answer
  becomes "no promotion".
- The pause bounds what the rule adds to the fresh ring; it reserves nothing for units that are fresh without
  the rule. They share the ring with the promoted units, owner by owner, and can wait longer than before: by
  about the time the fleet needs for the units the pause let in (up to the limit, plus what is promoted between
  two counts, which are 30 s apart per process).
- `served` is the class on the job row, not who transcribed the unit. A promoted unit that the vendor overflow
  pump moves keeps its row as it was, so it is labelled `promoted` although a vendor transcribed it; a
  vendor-route unit reads the class it was admitted with.
- A client that stamps old audio with a new capture time gets faster service for its own audio only: owners
  take turns inside a class, and spending checks are unchanged. Clamped or estimated capture clocks carry no age
  and never qualify.
- A fresh ring that is already queued for another reason (for example held units released together) pauses the
  promotion; the rule then changes nothing.

## Cost and rollback

Per qualifying upload of an admitted account: one flag evaluation from the in-process snapshot, and at most one
count aggregation per 30 s per process (billed as one read per 1,000 index entries). No new index: the count is
the autoscaler's `ready_for_capacity`. The histogram exports the same 9 label sets from start as before
(`served="recent"`); each other class adds a set only once it has served a unit, at most 36 and in practice
about 21 (15 series each), inside the existing `batch_pipeline_.*` keep rule. Rollback: deactivate the rule;
rows already promoted keep their place until served.
