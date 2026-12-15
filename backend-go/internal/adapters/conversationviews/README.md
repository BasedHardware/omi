# Conversation detail storage reader

The draft reads the tenant marker, conversation tombstone and parent in one
Firestore snapshot. It decodes reviewed standard transcript shapes and exposes
a partial typed read model. The wire renderer and both folder views are pending.

| Rule | Test |
| --- | --- |
| Tenant scope, conversation tombstones and the account marker gate the read | `TestReadDetailDeniesTombstonesAndOtherTenants` |
| Legacy defaults, overrides, inline segments and Python-written compressed bytes decode | `TestReadDetailDecodesStoredStandardTranscripts` |
| Protected and external transcript forms, locks and processing refuse without returning a partial row | `TestReadDetailRejectsUnsupportedStorage` |
| The capture poll opens encrypted transcripts, copies listen-path fields, skips hidden rows and names Python's next cursor | `TestCapturePollRow`, `TestNextCursorMatchesPython` |
| An expired empty `batch_live_v1` capture reads as noise, as Python's `empty_capture` does | `TestCapturePollStaleEmptyCapture` |
