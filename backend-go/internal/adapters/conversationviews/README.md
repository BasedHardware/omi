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
| A deferred GET with no query, or only `include_discarded` and `source`, hands off to Python after the snapshot when enabled, otherwise it remains a counted `enrichment_owed` refusal | `TestDetailOpenEnrichmentOwed`, `cmd/apid.TestDetailFallbackBurst` |
| The detail path has no read budget; its tail runs live summary, hold, then note cleanup as Python does | `TestDetailNoBudget`, `TestDetailHoldFinishOrder` |
| Bridges, bad hop ids, missing blobs and locked rows answer as Python; an odd subscription or an unaddressable id is a counted 503 | `TestDetailBridge`, `TestDetailTombstonedBadID`, `TestDetailMissingBlob404`, `TestDetailLockedSubscription` |
| A heal, an owed enrichment, the pending-audio status poll and an admission read stay on Python, counted; an unprovable transcript is a counted 503 | `TestDetailStaysOnPython`, `TestDetailUnprovableTranscript`, `TestDetailRejectedGroupingSidecarLeavesWire`, `TestDetailVisibleRaises`, `TestDetailLiveRecapCohortUnset` |
| Plain detail serves the owner's pending-audio row, returns 404 on absence and asks for a retry on a failed read. Legacy and disabled clients read stored detail. | `TestPendingAudioPythonDetail`, `TestPendingAudioWindowsAndFallback`, `TestPendingAudioWaitingAndStretch` |
