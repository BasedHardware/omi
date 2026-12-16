# Recover record WALs during the external Go Batch rollout

SCA-9468. An external sync owner can encounter a Python-owned record while
the rollout remains active. Both the capture snapshot and the authorized
intake target now request the same [sealed handback](2026-12-16-go-batch-handback-sync.md).
The transaction checks the external marker, exact engine and epoch, privacy
and the conversation's record owner. Step 0 and ordinary uploads cannot
initiate this transition. Rollout settings and the Go wire stay unchanged.

Workerd must finish outstanding work and return an empty page after all
receipts have been copied. During that interval other sync requests for
the same owner can also wait. A restored Go receipt keeps its original
handle or cancellation. Otherwise Python checks [record custody](../batch-pipeline.md#protected-record-custody).
Partial coverage keeps the WAL on the phone. A later ordinary upload can
enroll the owner again. New aliases, duplicate settlements and exact WAL
receipts read the pin in the commit transaction, adding one point read.

After release, compare both record refusal branches with handback completions,
drain and receipt-page waits, coverage waits and custody conflicts. Check
the overall hourly 503 count too. A change in attribution alone cannot show
that sync recovered. See `test_batch_go_pinned_record_guard.py` for both
HTTP paths and `test_batch_go_engine_emulator.py` for the epoch transition.
