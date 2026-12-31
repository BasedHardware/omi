# Keep late live words through Finish

An ordinary live append could land between the finalizer's read and save. Its
stale result could replace those words. The [live write](../conversation-lifecycle.md#end-checkpoint)
now advances the existing revision during processing or after completion and
keeps the recording a live sync target. Replay filtering happens before this
decision, including when a word joins an existing speaker turn.

The worker keeps its bounded revision retry. A second lost inline save rolls
back admission and returns a retryable 503. A completed recording's eligible
late words and refresh obligation commit together. The outbox sweep can
recover a missed wake. On a recording already held for pendant sync, an automatic
Finish can use the remaining late refresh for a short tail. The change adds
no flag or wire field. V3 and batch ownership remain unchanged.

If staging a refresh fails, the live writer abandons that transaction and
rechecks ownership in a fresh one. It saves the speech and a content-free
marker in the existing account-erased outbox. The marker has its own retry
time and no task binding. [Maintenance](../../../utils/enrichment/tail_repair.py)
rechecks the account, tombstone, owner epoch and live source before moving
the marker to the normal queue atomically. A newer enqueue or successful
notes save for the latest revision supersedes the marker. A failed marker
rotates behind other due work for two minutes. A Firestore outage that
prevents both transactions still relies on the socket's bounded RAM queue.

The [refresh budget](../../../utils/enrichment/tail_refresh.py) applies to
late live speech and sync End tails on the same conversation. Each word
saves immediately and restarts quiet. The interval doubles from 10 seconds
to at most 600 seconds as refreshes start. There is no periodic rewrite
while speech keeps arriving. A single pending refresh runs after quiet at
the first legal slot.

All automatic tail starts count toward six per rolling 30 minutes. Each
start reserves a regular slot. Only a typed `dependency_warming` failure
before a summary write and without a delivery receipt moves that start
to the warming allowance. Retry waits at least 15 minutes from the start.
An attempted write with an unknown outcome stays regular. Both classes
allow 12 starts per rolling day. Because the next outcome is unknown, a
start needs space in both classes. The outbox retains at most 12 start
times for each class across acknowledgments.

An existing first-summary deadline always takes priority. Both producers
carry the stored summary status into the same queue entry so a recording
that already has notes uses the refresh budget. Ordinary sync, manual
reprocessing and user-requested merges retain their own admission rules.

`omi_enrichment_tail_starts_per_conversation` samples each rolling count on a
committed lease. `omi_enrichment_tail_limited_total` counts committed deferrals
by limiting window. `omi_enrichment_tail_warming_total` counts committed
transfers into the warming allowance. `omi_enrichment_tail_repair_total`
counts pending, recovered and discarded markers. No metric carries
conversation or user identifiers.

Regression coverage lives in
[Firestore recovery races](../../../tests/integration/test_live_tail_repair_firestore.py),
[transaction tests](../../../tests/unit/test_sync_lineage_live_fences.py),
[queue tests](../../../tests/unit/test_outbox_firestore.py) and
[inline Finish tests](../../../tests/unit/test_conversation_search_date_validation.py).
