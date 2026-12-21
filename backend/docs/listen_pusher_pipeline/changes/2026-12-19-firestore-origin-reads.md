# Reduce repeated Firestore reads on four HTTP routes

SCA-3598 enables four read reductions by default for [upload and status](../sync-and-recovery.md#sync-storage-round-trips)
and [day paging and reconcile](../conversations-v3.md#day-pagination-and-reconcile-reads).
Each key defaults to 100. For rollback, Release sets the affected key to 0 in
`FIRESTORE_READ_LEVERS`, preserving the other entries. Removing the override
restores the default. The switches take effect when the updated runtime
configuration reaches the serving process.

Measure billed reads against acknowledged admissions and committed changes in
matched 24-hour windows. Keep backend routing, legacy polling and wake coalescing
constant. Check first-terminal latency, recovery, and visibility of edits and
deletes. The regression cases in `test_batch_pipeline_privacy.py`,
`test_home_hidden_run_pagination.py` and `test_conversations_v3_derived_budget.py`
cover transaction retries, live page mutations and linked-source reuse.

## SCA-3598 measurement and rollback

Verify coverage of admission, changed-row and origin counters on live revisions.
Compare matched traffic before and after deployment on each Python route.
Upload and status reuse snapshots only when privacy shadow checks are off.
Day paging requires a compatible client and the existing list cursor lever.
Reconcile requires a full pending page under the same builder lease.

For each origin, divide the increase in `omi_firestore_billed_reads_by_origin_total`
by the relevant count below. Confirm the same Go routing, client mix, bookmark
and lean-builder treatment, legacy poll schedule, and wake coalescing in both windows.

- Upload and status use first durable admissions from batch intake and the WAL
  handoff. Check the split and exclude duplicates. Report reads per poll separately.
- List uses distinct changed conversation rows per acknowledged commit across
  covered writers. Reconcile uses the reconcile subset. Check for changes in hard
  deletes and ambiguous writes, which the counter excludes.

Multiply each treatment rate by its control volume. The goal is at least 25%
fewer combined reads at that mix. Do not credit changes in polling or Go traffic.
Disable any read reduction that worsens acceptance, first-terminal latency, visibility of
edits or deletes, or recovery. Review the results with Margin by January 2, 2027.
