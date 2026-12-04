# Fenced child scans

Run `Tx.ScanChildren` inside `Store.Fenced`, before staging writes. Each call
reads one projected page from a direct child collection under the fenced
owner's `users/{uid}` document or one of its descendants.

| Rule | Test |
| --- | --- |
| A page contains projected, filtered rows from exactly one child collection. Ordered values and relative document paths form a stable cursor, including ties. | `TestTxScanChildrenPagesWithinTheOwnerAndProjectsFields` |
| The parent must belong to the fenced owner. Root scans, foreign cursors, unprojected scans, and limits outside 1–500 are refused. An optional `SetScanReadCounter` callback observes every invocation. | `TestTxScanChildrenRefusesInvalidScopesAndBoundsAndCountsCalls` |
| Discovery runs in the write transaction. A conflicting write to a scanned document causes Firestore to retry the transaction. | `TestTxScanChildrenRetriesWhenAScannedDocumentChanges` |
