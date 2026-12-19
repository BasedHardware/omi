# v3 builder: fewer wakes for the same owed work (SCA-6050 Phase 1)

Rollout switch `CONVERSATIONS_V3_WAKE_COALESCE`, default off; `on` enables it. Contract:
`../../listen_pusher_pipeline.mdx` (the `CONVERSATIONS_V3_WAKE_COALESCE` paragraph). Phase 0 attribution:
`2026-12-09-v3-wake-and-delivery-attribution.md`. Ramp: the `ramp` of its `config/feature-flags.yaml` row.

## Why

From 2026-12-01 to 12-09 reconcile attempts per v3 summary write went from 9.7 to 35.2. 66% of the 3.56M daily
pending marks found the recording already pending and still enqueued a wake; paged continuations were named by
lease token, so every pass bought its own delivery; a committed pass created one wake per unfinished group, hold
and settlement deadline.

## What (with the switch on)

- **C1, writes to owed work.** `triggers.changed` reads the owed epoch from the mark's own transaction
  (`store.mark_pending(..., owed=)`). When a `speech_write`, `batch_commit` or `sync_assign` write finds the recording
  already pending since at least `OWED_AFTER` (90 s), its wake is named `-owed-<epoch>-<slot>` (300 s slots)
  instead of by the minute: one task per owed epoch per slot, where every minute of writes added another. A
  fresh mark, owed work younger than 90 s and a future `v3_pending_since` (a builder's deferred wake) keep the
  minute name. A refused owed name keeps the `instant_live_text` `-late-` follow-up (`-owed-<epoch>-<slot>-late-<t>`),
  decided by C4 like a refused minute name: the owed task of the slot may already have run, and the next slot is
  only reached by another write.
- **C2, one ordinary wake per committed pass.** `_after_projection` collects the race retry, unfinished-group
  and held-End wakes and creates only the earliest (`wake_coalesce.OrdinaryWakes`). Every settlement deadline still
  keeps its own task, as before: a held row off the page of the pass an earlier wake starts must still be planned
  at its deadline (#26771). When a settlement deadline is due no later than the earliest ordinary wake, that pass
  (retried while busy) carries the work and no ordinary wake is created, unless a settlement wake could not be
  created. The pass the created wake starts re-derives the held End and the unfinished groups and owes their
  wakes again.
- **C3, paged continuations.** `_wake_unvisited_unlocked` names its task `-<minute>-unvisited` and
  `_wake_after_backoff` names its task `-backoff-<second>` (the backoff's expiry plus 5 s) instead of
  `-wake-<sha(token)>`. A backoff extended while a wake waits, or while it runs, ends at a later second, so its
  wake gets a fresh name after the new expiry.
- **C4, `instant_live_text` follow-up.** Before the `-late-` follow-up of a refused write-driven wake,
  `cloud_tasks.named_task_schedule` reads the refused task (BASIC view). The follow-up is skipped only when that
  task has not been dispatched (`dispatch_count == 0`) and its `schedule_time` is no later than the follow-up's
  own time, so it reads the write at least as soon. A dispatched task (running, or retrying after a busy answer),
  a free name, a later or missing `schedule_time` and any error keep the follow-up. HTTP 403 stops probing for
  the process.

`passes` (the ramp's first stage, set only on the runtime serving reconcile) turns on C2 and C3 alone. C1 runs
where writes land, and that runtime's own C4 probe stays off until the busy-dispatch pre-canary check passes.

## Readback

- `omi_conversations_v3_wakes_total{result="skipped"}`: wakes coalescing never attempted (C2 ordinary wakes under
  their source, C4 follow-ups under `late_follow_up`).
- `omi_conversations_v3_wakes_total{result="coalesced"}`: C1 writes whose owed name Cloud Tasks refused, the
  write joining that task. With the switch off this result never appears and `deduped` keeps main's meaning,
  so the 24 h readback compares `deduped` like for like.
- `deliveries_total{name_class}`: `owed`, `owed_late` (a refused owed write's follow-up: the owed task had
  already run), `unvisited` and `backoff`. `owed_late` against `owed` is the share of coalesced writes that still
  needed a fast follow-up.

## Safety

- Ends (`manual_end`), native ready, `finish_landed` and keyed wakes (`wake_key`) are never coalesced.
- A lost owed wake is replaced by the first write in the next slot, or at once when a pass moves the epoch; a
  write refused by an owed name that already ran keeps its `instant_live_text` follow-up. The `*/5` sweep still
  re-wakes anything owed for ten minutes, and the pass tail's `has_pending` still keeps the chain going for
  pending recordings a pass did not load.
- The builder lease still fences passes; C2 and C3 change only which tasks are created.
- C4 needs `cloudtasks.tasks.get` on the waking runtimes; without it the probe answers 403 once and the
  follow-up is created as before. Confirming BASIC-view `dispatch_count`/`schedule_time` in a non-prod queue,
  the grant and the probe's latency on the canary runtime is a pre-canary gate.

## Ramp

`passes` (the reconcile runtime's first ramp stage) enables only C2 and C3: one ordinary wake per committed pass
and named continuations. C1 owed-write names and the C4 follow-up probe stay off until a later stage. `on` enables all four.

## Rollback

Unset `CONVERSATIONS_V3_WAKE_COALESCE` (or `off`) on the runtimes it was turned on. It is read per call. Owed
and continuation tasks already queued still run, and they are ordinary builder passes.
