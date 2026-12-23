# Verify more than one Go receipt page

For #29267 the [private handback operator](../../../scripts/go_handback_pages.md)
can compare a complete external receipt set with successive 100-entry pages
from workerd. It checks the committed cursor and cancellation statuses and
reads back the full [Sync](../sync-and-recovery.md) ledger before and after
return to Python. Only a drained empty page with a fresh exact SQL seal
allows release. The existing [batch pipeline](../batch-pipeline.md) keeps
its admission policy, routing and retry budget. No job or flag is enabled.
Deploy the [writer guard](../../../scripts/go_handback_pages.md#one-writer-across-python-and-go)
to every Python and Go writer before use. Parking claims the cursor for
15 minutes on the Firestore clock. If a page committed, [reclaim](../../../scripts/go_handback_pages.md#interrupted-import-alert-and-recovery)
after expiry requires a new approval and full ledger comparison. Stop on
changed cancellations. Normal handbacks without an operator lease are unchanged.
