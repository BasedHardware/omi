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
