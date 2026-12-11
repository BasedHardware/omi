# Action-item scan order

[Request](../../action-items/requests/docstore-scan-order.md)

Set `DocumentIDDescending: true` on the date-filtered scan and reuse that direction when resuming its cursor. Other scans retain their current tie-break. Verify the matching composite index before handing off the route.
