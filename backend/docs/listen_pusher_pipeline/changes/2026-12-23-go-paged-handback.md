# Verify more than one Go receipt page

For #29267 the [private handback operator](../../../scripts/go_handback_pages.md)
can compare a complete external receipt set with successive 100-entry pages
from workerd. It checks the committed cursor and cancellation statuses and
reads back the full [Sync](../sync-and-recovery.md) ledger before and after
return to Python. Only a drained empty page with a fresh exact SQL seal
allows release. The existing [batch pipeline](../batch-pipeline.md) keeps
its admission policy, routing and retry budget. No job or flag is enabled.
Stop invoking the operator on uncertainty and reconcile prior writes.
