[Go session receipts](../sync-and-recovery.md#offline-upload-status-ownership)
now carry the speech total that apid previously dropped during conversion.
This preserves zero on failed uploads and adds no reads or usage writes.
Routing stays off by default. The apid tests `TestSessionStatusKeepsTheWorkerdWire`
and `TestCombinedHTTP/read-only` compare receipt values with workerd.
