# Conversation detail storage reader

The draft reads the tenant marker, conversation tombstone and parent in one
Firestore snapshot. It decodes reviewed standard transcript shapes and exposes
a partial typed read model. The wire renderer and both folder views are pending.

| Rule | Test |
| --- | --- |
| Tenant scope, conversation tombstones and the account marker gate the read | `TestReadDetailDeniesTombstonesAndOtherTenants` |
| Legacy defaults, overrides, inline segments and Python-written compressed bytes decode | `TestReadDetailDecodesStoredStandardTranscripts` |
| Protected and external transcript forms, locks and processing refuse without returning a partial row | `TestReadDetailRejectsUnsupportedStorage` |
| The capture poll is served through the read components (`capture.go`), equal to every recorded capture case, billing no more Firestore reads than Python | `TestCorpusCapturePoll` |
| A row Go cannot prove answers 503 with `Retry-After: 2`; where Python raises the whole request answers 500; each is counted by reason | `TestListWireUnprovenRefuses`, `TestListUnprovableNotDegraded`, `TestListRaiseRule`, `TestListRefillNonTimestamp` |
| A spent document budget, part-load budget or read deadline serves Python's truncated prefix | `TestListPagefillErrors`, `TestListLoaderBudget`, `TestListReadDeadlineContext` |
| The detail status poll and the plain read are served through the read components (`detailpoll.go`), equal to every recorded case of those shapes, billing no more Firestore reads than Python | `TestCorpusDetail` |
| The explicit open (`X-Omi-Recording-Detail: 1`) stays on Python by route rule: the decode answers 503 before any row is read | `TestCorpusDetailExplicitOpen` |
| A bare deferred GET hands off to Python after the snapshot when enabled, otherwise it remains a counted `enrichment_owed` refusal | `TestDetailOpenEnrichmentOwed`, `cmd/apid.TestDetailFallbackBurst` |
| The detail path has no read budget; its tail runs live summary, hold, then note cleanup as Python does | `TestDetailNoBudget`, `TestDetailHoldFinishOrder` |
| A row whose `deleted_conversations` marker exists is not served, as in Python: 404 on both detail reads, and hidden from every list, where the live row behind it takes its place. The marker is read in the page's or row's own snapshot, in the detail's one batch and in one batch per list page; past the first marked row the page reads markers ahead, so a run of them costs each row once more | `TestDetailHidesAMarkedRow`, `TestListServesTheLiveRowBehindMarkedOnes`, `TestListHidesMarkedRowsInEveryShape`, `TestListMarkedRowCannotFailThePage`, `TestListManyMarkedRowsStayLinear`, `TestMarkerReads` |
| A marker that cannot be read answers a counted 503 (`marker_unread`), never a 404 or an empty page: the apps keep a conversation on a 503 and drop it on the others | `TestDetailMarkerUnread`, `TestListMarkerUnread` |
| A card whose recordings lost a part to its owner's delete, lost their audio or cannot be verified is served as Python's `project_card` serves it: without the lines that touch the lost part, without the title and summary written from them, or 404 when nothing is left (`readmodel/disclosure`). The recordings and their deletion markers are read in the card's own snapshot; a card without recordings costs no read more | `TestCorpusDetail` (`detail-*-cut-*`), `disclosure.TestPythonAnswers`, `TestDetailCutsTheDeletedPart`, `TestCutReads` |
| When a recording, a marker or the owner's pairing cannot be read, the answer is a counted retryable refusal (`deletion_unread`, `pairing_unknown`), never the uncut card and never a 404. Python answers 404 there, which the apps take as a deleted conversation | `disclosure.TestUnreadIsNeverShown`, `TestDetailCutUnread`, `TestUnreadCutIsARefusal`, `TestDetailPairingUnknown` |
| A stored id that no Firestore document can have (a slash, `.`, `..`, `__x__`, over 1,500 bytes) names no marker, so the row is checked by its document id alone. Python refuses such a row's page with a 503 every time | `TestUnaddressableStoredIDIsCheckedByDocumentID` |
| Bridges, bad hop ids, missing blobs and locked rows answer as Python; an odd subscription or an unaddressable id is a counted 503 | `TestDetailBridge`, `TestDetailTombstonedBadID`, `TestDetailMissingBlob404`, `TestDetailLockedSubscription` |
| With the Omi flag rule `free-history-30d` on, a free account’s old note is a 402 with `X-Omi-Lock-Reason: history` for an account that was told, on a new enough app, decided as in Python; any doubt shows it (`backend/docs/free-history-30d.md`) | `TestDetailFreeHistory`, `readmodel/historygate` |
| A heal, an owed enrichment, the pending-audio status poll and an admission read stay on Python, counted; an unprovable transcript is a counted 503 | `TestDetailStaysOnPython`, `TestDetailUnprovableTranscript`, `TestDetailRejectedGroupingSidecarLeavesWire`, `TestDetailVisibleRaises`, `TestDetailLiveRecapCohortUnset` |
| Plain detail serves the owner's pending-audio row, returns 404 on absence and asks for a retry on a failed read. Legacy and disabled clients read stored detail. | `TestPendingAudioPythonDetail`, `TestPendingAudioWindowsAndFallback`, `TestPendingAudioWaitingAndStretch` |
