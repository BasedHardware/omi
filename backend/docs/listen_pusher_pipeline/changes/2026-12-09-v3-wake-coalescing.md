# v3 builder: fewer wakes for the same owed work (SCA-6050 Phase 1)

Kill switch `CONVERSATIONS_V3_WAKE_COALESCE`, default on. Contract: `../../listen_pusher_pipeline.mdx`
(the `CONVERSATIONS_V3_WAKE_COALESCE` paragraph). Phase 0 attribution:
`2026-12-09-v3-wake-and-delivery-attribution.md`.

## Why

From 2026-12-01 to 12-09 reconcile attempts per v3 summary write went from 9.7 to 35.2. 66% of the 3.56M daily
pending marks found the recording already pending and still enqueued a wake; paged continuations were named by
lease token, so every pass bought its own delivery; a committed pass created one wake per unfinished group, hold
and settlement deadline.

## What

- **C1, writes to owed work.** `triggers.changed` reads the owed epoch from the mark's own transaction
  (`store.mark_pending(..., owed=)`). When a `speech_write`, `batch_commit` or `sync_assign` write finds the recording
  already pending since at least `OWED_AFTER` (90 s), its wake is named `-owed-<epoch>-<slot>` (300 s slots)
  instead of by the minute: one task per owed epoch per slot, where every minute of writes added another. A
  fresh mark, owed work younger than 90 s and a future `v3_pending_since` (a builder's deferred wake) keep the
  minute name.
- **C2, one ordinary wake per committed pass.** `_after_projection` collects the race retry, unfinished-group
  and held-End wakes and creates only the earliest (`wake_coalesce.OrdinaryWakes`). Every settlement deadline still keeps its own
  task, as before: a held row off the page of the pass an earlier wake starts must still be planned at its
  deadline (#26771). When a settlement deadline is due no later than the earliest ordinary wake, that pass
  (retried while busy) carries the work and no ordinary wake is created, unless a settlement wake could not be
  created.
- **C3, paged continuations.** `_wake_unvisited_unlocked` and `_wake_after_backoff` name their task
  `-<minute>-unvisited` / `-<minute>-backoff` instead of `-wake-<sha(token)>`.
- **C4, `instant_live_text` follow-up.** Before the `-late-` follow-up of a refused write-driven wake,
  `cloud_tasks.named_task_dispatched` reads the refused task (BASIC view). The follow-up is skipped only while
  that task waits undelivered, because it will read the write. A delivered task, a free name or any error keeps the
  follow-up. `PermissionDenied` stops probing for the process.

Wakes that coalescing leaves out are counted `omi_conversations_v3_wakes_total{result="skipped"}` under their
source. Deliveries of the new names are `name_class` `owed`, `unvisited` and `backoff`.

## Safety

- Ends (`manual_end`), native ready, `finish_landed` and keyed wakes (`wake_key`) are never coalesced.
- A lost owed wake is replaced by the first write in the next slot, or at once when a pass moves the epoch.
  The `*/5` sweep still re-wakes anything owed for ten minutes, and the pass tail's `has_pending` still keeps
  the chain going for pending recordings a pass did not load.
- The builder lease still fences passes; C2 and C3 change only which tasks are created.

## Rollback

`CONVERSATIONS_V3_WAKE_COALESCE=off` on the runtimes that wake the builder. It is read per call. Owed and
continuation tasks already queued still run, and they are ordinary builder passes.
