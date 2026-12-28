# Give recent pending recordings the first wakes

After a pause, scanning every pending marker from the oldest can spend the entire
[recovery sweep](../../runbooks/conversations-v3.md#recovery-sweep) on a standing backlog.
The first query now covers markers from ten minutes through three hours old, inclusive.
With a half-hour schedule, that gives a marker five or six opportunities before it
joins the older pass. The second query covers the rest of the last seven days.
Both use the existing pending-age index and order by timestamp, then document path.

The [builder queue](../../../deploy/ops/prod.yaml) allows 256 concurrent dispatches
and 40 starts per second. A run attempts at most 256 distinct owners across the two
queries, one wave of builder slots or 6.4 seconds at the dispatch limit. This bounds
the burst on the shared backend-sync service even when the queue drains slowly.
The first query can use 192 attempts, leaving at least 64 for older work if time
permits. Every unused attempt carries over to the older pass in that run.

Each window has its own one-hour resume hint. The recent window admits new arrivals
on every run. The older pass keeps its upper bound until it finishes, while the
seven-day floor moves on every run. The cursor advances past held rows and owners
that still have pending work. Losing a hint repeats work without changing markers.
A single count aggregation with a five-second timeout and no retry measures the
rows before the floor. Their markers stay in place.

The [unit tests](../../../tests/unit/test_conversations_v3_sweep_failures.py) exercise
deadlines, failure limits and resume behavior. The [Firestore emulator tests](../../../tests/integration/test_conversations_v3_sweep_firestore.py)
cover both ranges, timestamp ties and the count. Owed summaries use a separate
document-name scan and retain their existing policy. No flag, schedule, index or
schema change is required. Revert the change to restore the previous sweep.
