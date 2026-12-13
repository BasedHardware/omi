# v3 builder: where a pass spends its time

Measurement only, no switch: nothing reads the numbers back and the pass does the same work in the same order.

## Why

On 2026-12-01 a user's End on a 13-word conversation got its title 21 s after the stored text landed. The
builder queues had no dispatch delay in that minute, and builder tasks on `backend-sync` sampled in the same half
minute took 17 s at the median (61 s at the 90th percentile). The task duration was the only number available:
it does not say whether the time went into the lease, the load, the outline model call, the commit or the
summaries the same task writes, so the 21 s could not be split.

## What

`utils/conversations/v3/pass_timing.py` wraps `service.reconcile`. The pass marks the end of each stage and the
wrapper observes, once per pass chain (follow-up passes add to the same chain, as for
`omi_conversations_v3_reconcile_billed_writes`):

- `omi_conversations_v3_pass_stage_seconds{caller,stage}`: `stage` is `lease`, `load`, `stretch`, `outline`,
  `plan`, `commit`, `after`, `summaries`, `tail` or `total`; `caller` is `builder` (background wake), `user`
  (a wake on the user queue lane), `on_open` or `backfill`. A stage the pass never reached is not observed.
  Exported from `backend-sync` (`deploy/cloud_run_gmp_backend_sync.yaml`) and from the workers on the shared
  sync profile (`deploy/cloud_run_gmp_sync.yaml`).
- One log line for a chain of 10 s or more: `event=v3_pass_timing caller=… outcome=… owner=<hashed tag>
  passes=… total_ms=… <stage>_ms=…`. Shorter chains log nothing.

What each stage covers:

| Stage | Covers |
|---|---|
| `lease` | experiment warm-up, back-off read, lease claim |
| `load` | recordings and stored conversations |
| `stretch` | owner End cuts, grouping into stretches |
| `outline` | outline model calls (title included) and their stored copies |
| `plan` | planned rows, adoption of existing ids |
| `commit` | the commit transaction |
| `after` | wakes, settlement, the live title call |
| `summaries` | owed summaries written in this task, or handed to their queue |
| `tail` | lease release, pending check, next wake |

## Reading it

`stage="outline"` is wall-clock time of the whole outline step, so concurrent model calls overlap. For an account
on `stage_queues`, `summaries` of a `builder` pass is only the hand-off; for other accounts it is the summary
itself. `total` is the builder function, not the Cloud Tasks request (no queue wait, no request handling).

Tests: `tests/unit/test_conversations_v3_pass_timing.py`.
