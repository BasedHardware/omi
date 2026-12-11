# Canonical review source projection

Provide a canonical item decoder that can be reused by review detail and future list projections. Proposed adapter signature:

```go
func decodeReviewSource(fields map[string]any) (reviewSource, error)
```

`reviewSource` supplies status, ledger commit, item revision, content hash and promotion route. Decode and validate the full persisted source before returning those fields. Python's reference is `backend/database/review_queue.py:366-405`, which calls the `MemoryItem` parser in `backend/models/product_memory.py:181`. A projection that decodes only the five matching fields cannot establish that the source item is valid.

Use one `docstore.FencedRead` for the queue row and source. Confirm how parity accounts for the mandatory deletion-marker read for an otherwise one- or two-read Python handler. Keep the recorder's measured counts intact.
