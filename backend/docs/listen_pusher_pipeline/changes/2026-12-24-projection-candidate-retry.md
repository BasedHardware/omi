# Isolate failed projection candidates

One unreadable job or invalid pinned policy could prevent an entire page of
persisted receipts from reaching the follow-up queue. Both discovery modes now
check the remaining rows before retrying each failed candidate once. The retry
reads the result again, discards earlier hints and uses the same policy checks.
The ordinary transactional privacy and ownership checks still gate completion.

The process skips a twice-failed candidate for 60 seconds. Regular discovery
can pick it up after that. Existing eligible rows return on cursor wrap.
No backfill, index, flag or ledger changes. The follow-up outcome counter
distinguishes `candidate_retried`, `candidate_skipped` and `candidate_cooldown`.
