# The delayed erasure queue moves again

A deleted conversation is erased a second time within a day, for what landed late. On 25 December 34,984 of these
jobs were due, 33,058 of them more than a day late. Three faults kept the queue on one person:

- A leader postpones the jobs it takes, but the next leader looked at their first due time and took the same 200.
- Work that did not fit into one run went behind the whole backlog.
- Every minute one more job of the same person began the same traversal from the start.

Now a pass picks people, oldest delete first, with one traversal each. An unfinished one goes on from its cursor.
At most 4 delayed runs go at once and 2 start per pass, and none starts while a user's own delete waits,
while the pass's own reads take 0.5 seconds or more, or while a live run has saved no step for 2 minutes.
Legal-hold, tombstone, generation and account-gate checks are unchanged.

`CONVERSATION_DELAYED_ERASURE_MAX_RUNNING` and `CONVERSATION_DELAYED_ERASURE_STARTS_PER_PASS` set the pace; 0 stops
new delayed runs. A new metric and alert show how far the oldest job is past its plan. No migration or new index.

Contract, rollout and rollback: [runbook](../../runbooks/conversation-purge-coalescing.md), "Delayed pass".
Tests: [the three causes](../../../tests/unit/test_delayed_purge_causes.py),
[the queue](../../../tests/unit/test_delayed_purge_queue.py) and
[real transactions](../../../tests/integration/test_delayed_purge_emulator.py).
