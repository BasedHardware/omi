# A background labels-only speaker run after a resolver that ran out of time (off by default)

## What changed

- When the resolver of a user's End or a v3 summary stops on its time limit at 45 s or less without resolving (it
  reached its limit, or recorded `budget`, `placement_deadline`, or a `read_budget` stop at its own deadline),
  `speaker_label_rerun.offer` queues one named Cloud
  Task per conversation and transcript version (`slr-` + a hash of owner, conversation and
  `transcript_membership`). It goes on backend-sync's own `sync-jobs` queue and `/v2/sync-jobs/run`, 300 s later.
  Other paths (finalization jobs, backlog, auto-retry, backfill) are not offered. The synchronous End
  (`process_in_progress_conversation`: dispatch off or the owner's own keys) now runs on path `end` too.
- A `read_budget` stop records `read_stop`: `deadline` when the read stopped at the resolver's own deadline, `cap`
  when a fixed cap stopped it first (the 30 s read cap, object or byte caps, the attempt cap, a failed listing).
  Only `deadline` is offered: more time does not lift a cap. The first stop in a run names it. Rows stored before
  this field have no `read_stop`, so `offer_past` does not count their `read_budget` stops.
- Synchronous End rows now store `path: 'end'` instead of `'other'`; anything split by path moves with them.
- On the resolver's thread the offer does only in-memory checks. The Redis count and the enqueue (5 s timeout, no
  retry) run on the bounded `speaker_label_offer` executor; a full queue drops the offer.
- The task reads the stored row and runs the resolver again with the full ceiling (`speaker_budget` path `labels`,
  120 s on backend-sync, with no notes reserve). It runs without the final pass and without owner-profile repair.
- It writes only a resolved result, and only speaker fields (plus `v3_memory_pending` / `v3_memory_hash` when
  arming memory extraction below), through `persist_speaker_resolution_if_current`: any write meanwhile refuses it,
  and the person's own names are applied on top.
- **Memory arming on owner discovery:** when an eligible, completed, visible v3-derived conversation (not
  deleted, discarded, locked, private, e2ee, backfilled, historical, `terminal_no_derived_effects`, passive,
  `server_minimum`, or `v3_process_pending`) transitions from owner-unknown (no `is_user=True` segment) before the
  rerun to owner-known (at least one `is_user=True` segment) after it, and was not already armed or extracted for
  that resolved content (`v3_memory_hash`, `v3_memory_pending`, `v3_memory_done`, `v3_memories_extracted`), the same
  CAS transaction atomically arms `v3_memory_pending` and wakes the v3 memory stage (`triggers.enqueue_memory`).
  If the owner was already known before the rerun or stays unknown after it, nothing is armed. Zero summary
  rewrites, tasks, `v3_created_pending`, pushes, mail or webhooks.
- It skips a row that is not completed, is deleted, discarded or locked, is a desktop or phone recording, has
  private cloud off, was split by the final pass, is already resolved, or whose transcript changed since the offer.
  The source, private-cloud and split checks also run at offer time, so such rows use no cap slot.
- Limits:
  - `SPEAKER_LABEL_RERUN_DAILY_CAP`: 5,000 a UTC day, counted twice in Redis: queued runs at offer time (a
    duplicate name gives its slot back) and started runs, retries included. Both fail closed.
  - `SPEAKER_LABEL_RERUN_CONCURRENCY`: 2 runs per instance at once. Past that the handler answers 409 (the
    task-target retry contract; 429 or 503 would slow the whole queue) and Cloud Tasks retries. The last attempt
    answers 200 and counts `dropped_busy`.
- Admission: `SPEAKER_LABEL_RERUN_ENABLED` and an owner on `SPEAKER_LABEL_RERUN_OWNERS` (owner tags or `*`, from
  Secret Manager) or inside `SPEAKER_LABEL_RERUN_PERCENT`. Nothing is set in prod by this change, so it runs dark.
- `offer_past` queues the same run for an owner's earlier timed-out Ends and summaries, one a minute. Nothing calls
  it yet.
- Metrics: `omi_speaker_label_rerun_total{stage,outcome}`, `omi_speaker_label_rerun_run_seconds`,
  `omi_speaker_label_rerun_queue_age_seconds`. Log `event=speaker_label_rerun` carries an owner tag, never an id.

Contract: [speaker resolution in sync-and-recovery](../sync-and-recovery.md).

## Why

At 45 s, about 14,000 conversations a day end with a timed-out resolver on backend-sync. 149 of 150 sampled ones
are stored without resolved speakers, against 140 of 150 for runs that resolved (Dec 13). Nearly all of them are
v3 passes, which keep 45 s so their notes keep their time. The batch final pass is switched off on every service,
so the resolver is the only thing that names speakers.

## Rollout

Ships dark in the same backend-sync release as #28444. Switching it on needs a Secret Manager secret
`SPEAKER_LABEL_RERUN_OWNERS` (version 1 `none`, accessor for the backend runtime account) and two overlay entries on
backend-sync. Order: a QA account with a long recording, Nik's account, about 20 accounts, 10%, then everyone.
After the 20: labels before and after, time to labels, refused or lost renames, queue age, and cost per 1,000 runs.
Every stage also watches the diarizer's p95 latency and the End resolver's timeout rate, since reruns share the
embedding service with End and live calls. The cap stays 5,000 until the 20-account stage measures the cost.
Rollback: `SPEAKER_LABEL_RERUN_ENABLED=false`. Queued tasks then end as `skipped_off`.
