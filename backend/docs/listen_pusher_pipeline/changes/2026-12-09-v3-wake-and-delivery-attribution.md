# v3 builder: who wakes it, and what each delivery did (SCA-6050 Phase 0)

Measurement only, no switch: task names, scheduling, retries, answers and Firestore reads and writes are
unchanged.

## Why

From 2026-12-01 to 12-09 reconcile attempts per v3 summary write went from 9.7 to 35.2 and origin reads per
summary write doubled. Every wake goes through `triggers.changed` → `store.mark_pending` → `triggers.enqueue`,
and task names reach logs only as hashes, so the wake source of a delivery could not be recovered. The
`reconcile_billed_writes` histogram showed 416k chains/day with 0 writes and 320k with exactly 2, but 2 writes
could be a lease claim and release or a claim plus one real write, so the no-op share was a guess.

## What

`utils/conversations/v3/wake_attribution.py` adds two counters (closed label sets):

- `omi_conversations_v3_wakes_total{source, result}`: each create attempt of a builder task
  (`triggers.enqueue`) or summary stage task (`triggers.enqueue_summary`), once, by the call site that asked.
  `source` is required on `enqueue`, `changed`, `enqueue_pending` and `enqueue_summary`; a unit test scans every
  production call for a literal from `WAKE_SOURCES`. The `instant_live_text` `-late-` follow-up is its own
  attempt under `late_follow_up`. `result` is `created`, `deduped` (Cloud Tasks refused the name) or `error`.
- `omi_conversations_v3_deliveries_total{name_class, outcome, writes}` on `/v1/conversations-v3/reconcile`:
  `name_class` is the task-name shape from `X-CloudTasks-TaskName` (`minute`, `end`, `native`, `settle`,
  `wake`, `finish`, `late`, `stage`, `unknown`); `outcome` is how the route answered; `writes` is `0`,
  `lease_only`, `work` or `unknown` (write probe off).

`lease_only` is exact, not inferred from a count. The Firestore write probe keeps a per-delivery tally
(`count_delivery_writes`) that `suspend_committed_write_count` does not pause, so summaries a delivery writes
after its builder chain count. The lease module marks its claim, renewal and release transactions
(`lease_bookkeeping`); only writes inside those to a `conversation_v3_leases` document count as bookkeeping.
Backoff, cursor or page state the store writes to the same lease document, and a refund written in a claim's
transaction, are work.

Both families are added to the keep lists of `deploy/cloud_run_gmp_sync.yaml` and
`deploy/cloud_run_gmp_backend_sync.yaml`; listen and pusher keep `omi_.*`.
