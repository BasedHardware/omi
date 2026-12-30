# Manual merges wait for a busy account gate

Before source cleanup, a durable merge can retry a refused write step twice. The two waits share a
15-second deadline per step. The worker checks the account gate and renews its lease before trying
again. Account deletion, an unreadable gate or a lost lease stops the retry. Each summary attempt
starts with fresh input and only the successful attempt contributes deferred actions.

On rollback, the transaction removes its own claim even if another writer already completed the
source. Only a Python-owned source still marked as merging returns to completed. Held merges and
claims belonging to other jobs stay in place. This ships with the worker, with no flag or backfill.

Group `conversation_merge` events by `outcome`, `exception_type` and `site`. For a processing error,
check `http_status`, `cause_type` and `cause_site`. For an invalid argument, `size_limit` distinguishes
a document or field limit from a request limit. A value of `none` means no size limit was recognized.
A gate retry can succeed, so count rollbacks from job outcomes.

See the [worker tests](../../../tests/unit/test_merge_unreadable_marker.py) and
[transaction tests](../../../tests/unit/test_conversation_merge_jobs.py).
