# Speaker resolution gets up to 120 s on backend-sync for work nobody waits on (#28444)

## What changed

- `CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS` is `120` on backend-sync only, and is now a ceiling
  (`utils/conversations/speaker_budget.py`). Time above the 45 s default goes only to `EXTRA_TIME_PATHS`
  (`backfill`, `backlog`), and only while an active v3 pass or request deadline still keeps 90 s, the v3 notes
  call's own timeout, for the steps after the resolver.
- Every summary someone may be waiting on keeps 45 s: a user's End (the v3 summary of a user-ended row and a
  `CLIENT_FINALIZE` job), every v3 summary (also with the pass budget switched off), every finalization job
  (`CAPTURE_END` is the first summary of a silence-ended conversation) and the summary auto-retry (its 165 s
  request also covers people, persist and apps after the notes). Untagged work keeps 45 s. No path gets less.
- An empty, unparsable or out-of-range value (above 300 s) falls back to 45 s and records a fallback on every run.
- `resolver_exit` gains `path` (every exit) and `limit_s` (the effective limit, whole seconds; every exit after
  the limit is set). These are Python-only: the paused Go sync port writes its own capture-only resolver row.

Contract: [speaker resolution in sync-and-recovery](../sync-and-recovery.md).

## Why

On backend-sync, Dec 13 17:22-18:22Z (a ~10% log sample), 81 of 182 conversations with 40+ segments ran out of
time in revalidation at 45 s. Nearly all slow requests that hour were v3 passes, which keep 45 s here; a
background labels-only run gives those the full ceiling later. This change adds the ceiling, `path` and
`limit_s` that run needs.

## Rollout

Ships with the prod overlay, together with the background labels-only run (off by default). Rollback: set the
value to `'45'`. Done check over one serving hour: `resolver_exit` split by `path` and `limit_s`; `backfill` and
`backlog` timeouts down; no growth in finalization errors, queue age, time to first summary or `budget_yield`.
