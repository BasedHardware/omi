## C1 recording rules and rollout (SCA-10135)

The [v3 task contract](../conversations-v3.md#recording-derived-conversations-v3) carries the write
producer's assignment into backend-sync. For a shared task name the first accepted payload wins.
`omi_conversations_v3_deliveries_total` retains every delivery, including busy and retry attempts.
Budget continuations retain the original cohort and drop the wake timestamp so each extra delivery
counts toward that cohort without another latency observation.
`c1_cohort="unknown"` covers legacy and owner-only tasks and stays out of the C1 comparison.
`omi_conversations_v3_c1_wake_seconds` runs from the triggering write wake to handler entry, including
the wait for a late slot. A busy response counts as a delivery even if the builder cannot take the lease.

`omi_conversations_v3_c1_conversations_total` counts the first committed lock of each live derived
window. Source recording IDs determine its bucket under the current percentage, just as at write time.
Mixed-arm windows, backfills and already locked projections are excluded. The denominator measures
completed output in the same hour. It does not join individual requests across hours.
`omi_conversations_v3_c1_finish_seconds` measures elapsed time from the window's last speech
(`finished_at`) to that commit for `settle` and `backoff` deliveries. Neither a busy attempt nor a replay
counts as a finish. No IDs appear in metric labels and the observations need no new database reads.

### Release checks

1. Confirm `passes` and literal `0` on backend, backend-integration, backend-sync, backend-sync-backfill,
   backend-listen, pusher and batch-pipeline-worker. Image-only worker deploys may preserve old env.
   Install `backend/charts/monitoring/wake-coalesce/recording-rules.yaml` as GMP GlobalRules.
   Verify the raw backend-sync control counters and both histograms. At zero the comparison should be
   absent. Test the expressions with `python tests/promql/wake_coalesce.py` from backend with promtool on PATH.
2. Release owns target SHA, authorization and forced trip to zero. Start at 1% only after proof.
   Use a full stable hour at each rung to exclude assignments in flight. Check both cohorts have
   at least 100 conversations, deliveries per conversation ratio ≤0.85, wake p95 delta ≤10 seconds
   and finish p95 delta ≤0 for each class. Missing data holds expansion. Repeat at 25%.
3. At 100% there is no concurrent control. Before promotion, verify a representative clean control hour
   and pin **only** the passes selectors to its end in Unix seconds. Render the same resource from
   the repository root with the following command and check the result in GMP before switching.
   Keep that reference for the 24-hour readback. If a matched hour or either finish class is unavailable,
   hold expansion. Roll back by restoring zero and the unpinned rules.

```sh
sed '/c1_cohort="passes"/s/\[1h\]/[1h] @ '"${CONTROL_END_SECONDS:?}"'/' backend/charts/monitoring/wake-coalesce/recording-rules.yaml
```
