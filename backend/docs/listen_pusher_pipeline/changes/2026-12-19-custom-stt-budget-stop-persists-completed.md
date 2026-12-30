# Custom-STT budget stop persists the completed transcript row

## Why

When a custom-STT conversation's processing budget is exhausted, `process_conversation` skipped Omi-paid
post-processing but only set `status=completed` in memory and reported "not persisted". Callers that had already
admitted the row to `processing` never saw it completed:

- Sync End (`routers/conversations.py`) CAS-flips the row to `processing` before processing; the admission guard
  rolls back only on an exception, so the row stayed `processing` until the 300 s orphan sweep.
- v3 (`utils/conversations/v3/service.py`) raises `v3_processing_not_completed` on an unpersisted result, so the
  processing retried and could end `tile_state=failed`.

## What

The budget stop now persists the existing row as `completed` with a model-free title when it has none, the
transcript untouched and `terminal_no_derived_effects=True`, through the same fenced persist as the historical
minimum. It reports `persisted` with `TERMINAL_NO_DERIVED_EFFECTS`. No model call, no derived effects, no billing or
entitlement change.

Rollback: revert the PR.
