# Fenced child scans

Run `Tx.ScanChildren` inside `Store.Fenced`, before staging writes. Each call
reads one projected page from a direct child collection under the fenced
owner's `users/{uid}` document or one of its descendants. The session writer
meters returned documents and counts at least one read per query attempt.

| Rule | Test |
| --- | --- |
| A page contains projected, filtered rows from exactly one child collection. Ordered values and relative document paths form a stable cursor, including ties. | `TestTxScanChildrenPagesWithinTheOwnerAndProjectsFields` |
| The parent must belong to the fenced owner. Root scans, foreign cursors, unprojected scans, and limits outside 1–500 are refused. | `TestTxScanChildrenRefusesInvalidScopesAndBounds` |
| Discovery runs in the write transaction. A conflicting write to a scanned document causes Firestore to retry the transaction. | `TestTxScanChildrenRetriesWhenAScannedDocumentChanges` |

# Fenced reads

`Store.FencedRead` runs a read-only transaction that first reads the owner's deletion marker.
It returns `ErrOwnerDeleting` before the callback runs when the marker forbids access, an
error when the marker cannot be read, and takes no locks. A write inside it fails.

| Rule | Test |
| --- | --- |
| Reads see documents only while the marker allows; a deleting owner is refused before the callback; a write fails and does not land; an ended guard is refused. | `TestFencedReadSeesDocumentsOnlyWhileTheMarkerAllowsAndNeverWrites` |
| `TenantReadTx.DeletedConversations` checks up to 5,000 distinct conversations in the caller's snapshot, one read each. An ID that Firestore cannot store is left out. Another owner's marker does not count. A failed read returns no result and `ErrDeletionsUnread`. | `TestDeletedConversations`, `TestDeletedSet` |
| `TenantReadTx.SourceStates` tells which conversations a derived record may still quote. Each conversation, recording and marker is read at most once per call. A merged conversation has the state of the one that holds its words, at most 16 merges away. A released record outlives a conversation that left no marker. A failed read returns `ErrDeletionsUnread`. | `TestSourceStates`, `TestSourceStatesReadsEachConversationOnce`, `TestSourceStatesReadsAMergeChainOnce`, `TestSourceStatesFailClosed` |
| `SourceStates` withholds a capture with an untrusted clock from before its device was paired, and a card whose recordings or claimed conversations are deleted, withdrawn or malformed. | `TestSourceStatesWithholdUntrustedCapturesFromBeforePairing`, `TestSourceStatesFollowTheRecordingsBehindACard` |
| `TenantReadTx.NewestDeletion` returns the owner's marker with the latest `deleted_at` for one read, from the single-field index. A failed read returns `ErrDeletionsUnread`. | `TestNewestDeletion`, `TestDeletedConversations` |

# Size rejections

A write over Firestore's 1 MiB document limit is a `DocumentSizeError`. A write with one field
value over 1,048,487 bytes stays a rejected `CallError` and also matches `ErrFieldSize`. Neither
keeps the server's message.

| Rule | Test |
| --- | --- |
| A document size rejection keeps only a digest of the path it names. | `TestNamedSizeRejectionPreservesOnlyBoundedIdentity` |
| A field size rejection is rejected, matches `ErrFieldSize` and keeps no message text. Other invalid arguments do not match. | `TestFieldSizeRejectionStaysRejectedAndIsMarked` |

# Global child scans

`ScanGlobalChildren` shares the child query builder for offsets, inclusive starts
and document ID tie breaks. Global child pages still require a projection and
allow at most 500 rows. See `TestGlobalChildrenHonorPageOptions` and
`TestScanGlobalChildrenPagesACollectionUnderANonTenantDocument`.
