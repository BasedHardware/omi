# 2026-12-25 — An unanswered memory call stays owed

When the memory provider did not answer, a settled conversation was marked finished with no memories.
`utils/conversations/lazy_enrichment.py` now keeps the outbox row armed for them, on the lazy and the eager path.

**Limits.** 8 memory calls for the same words, over about 19 hours, and 40 in a conversation's whole life; the same
two limits hold separately for the automatic summary app. A call is counted before it is made, on the exact row that
was read. The end of the limit is stored as `given_up`, never as `done`.

**State.** `demand_memories` and `demand_app` on the conversation row. While memories are owed, no finished mark
(`demand_enrichment_applied_hash`, `go_eager_applied_revision`) is written.

**Rollout.** A worker on the previous release can still take a retry during an outage and call it finished. To rule
that out, pause the queues that deliver enrichment, move all traffic to the new revision, then resume.
