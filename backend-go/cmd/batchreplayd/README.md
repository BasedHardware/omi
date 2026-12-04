# Offline batch replay candidate

`batchreplayd` serves the [replay protocol](../../../backend/testing/batch_replay/PROTOCOL.md)
on IPv4 loopback. It creates an isolated database on an explicitly supplied
local replay Postgres instance and loads only the two digest-pinned recognition
fixtures. It exits on SIGTERM and drops the case database.

From `backend-go`:

```sh
./cmd/batchreplayd/local.sh --go-aa
./cmd/batchreplayd/local.sh --tier S
```

The first command runs two sandboxed Go candidates per case. It compares every
nonempty checkpoint prefix with the shared comparator CLI after changing
only the left transport envelope. The second uses the shared Python driver. Set `REPLAY_REPORT` to an empty
directory outside Git worktrees to retain one value-free comparator report per
case in what-if mode. Run `python3 cmd/batchreplayd/details.py "$REPLAY_REPORT"`
to group its findings by lane and family.

| Rule | Check |
| --- | --- |
| Checkpoint and records require a valid step sequence. A malformed request cannot advance the sequence. | `TestProtocolRejectsOutOfSequenceRequests` |
| The candidate accepts only the local Postgres bootstrap endpoint. | `TestDatabaseRejectsNonLocalAndAlternateEndpoints` |

`TestRecordedStrictSilenceThroughKernelAndFirestore` drives recorded S12 through
the Go admission bridge, a real external queue claim, atomic compute settlement,
ordered commit, the Firestore empty-part receipt and completed phone status.
It uses local queue-transaction fixtures for the pending Platform APIs. It
does not replace the protocol replay's broader kernel-vs-Python parity run.
