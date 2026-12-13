# Speaker resolution gets up to 120 s on backend-sync, without taking time from notes or an End (#28444)

## What changed

- `CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS` is `120` on backend-sync only, and is now a ceiling
  (`utils/conversations/speaker_budget.py`). Time above the 45 s default goes only to named background paths
  (`summary`, `backfill`, `finalization`, `backlog`, `auto_retry`), and only while an active v3 pass or request
  deadline still keeps 90 s, the v3 notes call's own timeout, for the steps after the resolver.
- A user's End keeps 45 s on every path: the v3 summary of a user-ended row (`_process`, inline or its own task)
  and a `CLIENT_FINALIZE` finalization job. Untagged work keeps 45 s. No path gets less than 45 s.
- With a 120 s v3 pass and summaries admitted at 90 s left, v3 summaries in practice stay at 45 s. Finalization
  and the processing backlog get 120 s; the summary auto-retry gets about 75 s of its 165 s request.
- An empty, unparsable or out-of-range value (above 300 s) falls back to 45 s and records a fallback.
- `resolver_exit` gains `path` and `limit_s` (the effective limit, whole seconds).

Contract: [speaker resolution in sync-and-recovery](../sync-and-recovery.md).

## Why

On backend-sync, Dec 13 17:22-18:22Z (a ~10% log sample), 81 of 182 conversations with 40+ segments ran out of
time in revalidation at 45 s. A config-only 120 s would have let the resolver use the v3 pass's notes time and
the auto-retry's request time.

## Rollout

Ships with the prod overlay. Rollback: set the value to `'45'`. Done check over one serving hour, 40+ segments:
timeouts under 10%, resolved at least doubled, split by `path`; no growth in finalization errors, queue age,
time to first summary, `budget_yield` or failed auto-retries.
