# Reduce repeated Firestore reads on four HTTP routes

SCA-3598 adds default-off switches for [upload and status](../sync-and-recovery.md#sync-storage-round-trips)
and [day paging and reconcile](../conversations-v3.md#day-pagination-and-reconcile-reads).
Release can reset each key to 0 independently. No activation ships here.

Measure billed reads against acknowledged admissions and committed changes in
matched 24-hour windows. Keep backend routing, legacy polling and wake coalescing
constant. Check first-terminal latency, recovery, and visibility of edits and
deletes. The regression cases in `test_batch_pipeline_privacy.py`,
`test_home_hidden_run_pagination.py` and `test_conversations_v3_derived_budget.py`
cover transaction retries, live page mutations and linked-source reuse.
