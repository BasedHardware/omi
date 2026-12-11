# apigate

The HTTP shell's account-deletion gate over Firestore. It implements `apix.Gate`: it reads
`account_deletions/{uid}`, the marker the Python backend writes, through
`docstore.Store.ReadDeletionMarker`, and hands the shell what it found. The decision is
`apix/rules.Gate`, not this package. Design: [`docs/ports/apix/DESIGN.md`](../../../docs/ports/apix/DESIGN.md).

`New(store, readTimeout)` takes an open `*docstore.Store` and the bound on one marker read,
which must be positive. `Status(ctx, tenant)` is one Firestore read.
`Ready(ctx)` is the readiness probe for `apix.Server.AddReadiness`.

There is no cache. The gate read is the early, cheap refusal; what stops a write for an
account being deleted is the marker read inside each `docstore.Fenced` transaction.

It reads no environment, logs nothing and registers no metric.

## Rules and the tests that hold them

The tests run on the Firestore emulator (`scripts/with-firestore.sh`).

| Rule | Test |
| --- | --- |
| The state is the marker's `wipe_status` field. For every marker Python was recorded with, the shell's decision over what the adapter read is Python's, and equals the write fence's (`docstore.Blocks`) | `TestStatusAndDecisionMatchPythonForEveryRecordedMarker` |
| A marker document with no fields exists, and blocks. No document is "no marker" | `TestStatusOfAMarkerWithNoFieldsExistsAndBlocks` |
| A marker that cannot be read is an error, never "no marker". The read is bounded by the gate's own timeout, so through the shell an unreachable Firestore is the retryable 503 well inside the route's deadline, and the handler does not run | `TestStatusReturnsAnErrorWhenTheMarkerCannotBeRead` |
| `Ready` reads the marker collection; `New` refuses a nil store and a missing read timeout | `TestReadyReadsTheMarkerCollection` |
| Deletion that starts after the gate read and before the handler's write: the fenced write is refused, the shell answers the gate's response, and nothing is written | `TestGateReadThenDeletionStartsFencedWriteIsRefused` |
