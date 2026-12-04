# Offline batch replay candidate

`batchreplayd` serves the [replay protocol](../../../backend/testing/batch_replay/PROTOCOL.md)
on IPv4 loopback. It creates an isolated database on an explicitly supplied
local replay Postgres instance and uses an isolated project on a loopback
Firestore emulator. It loads only the two digest-pinned recognition fixtures.
The protocol drives kernel admission, draw and settlement of GPU leases,
ordered commit, protected assignment, follow-up and completion. The replay
settlement adapter bridges the remaining Platform transaction seam. Synthetic
index and fair-use ports keep the test local. It exits on SIGTERM and drops the case database.

From `backend-go`:

```sh
./cmd/batchreplayd/local.sh --go-aa
REPLAY_REPORT="$(mktemp -d /tmp/batch-replay-report.XXXXXXXX)" ./cmd/batchreplayd/local.sh --tier S
```

The first command runs two sandboxed Go candidates per case. It compares every
nonempty checkpoint prefix with the shared comparator CLI after changing
only the left transport envelope. The second uses the shared Python driver. Set `REPLAY_REPORT` to an empty
directory outside Git worktrees to retain one value-free comparator report per
case in what-if mode. Run `python3 cmd/batchreplayd/details.py "$REPLAY_REPORT"`
to group its findings by lane and family. The checkpoint cost line reports
case totals and the number of committed units. The Firestore proxy excludes
direct setup and observation traffic. The private Postgres snapshots exclude
migrations and tagged observation SQL.

| Rule | Check |
| --- | --- |
| Checkpoint and records require a valid step sequence. A malformed request cannot advance the sequence. | `TestProtocolRejectsOutOfSequenceRequests` |
| The candidate accepts only the local Postgres bootstrap endpoint. | `TestDatabaseRejectsNonLocalAndAlternateEndpoints` |

`TestRecordedStrictSilenceThroughKernelAndFirestore` drives recorded S12 through
the Go admission bridge, a real external queue claim, atomic compute settlement,
ordered commit, the Firestore empty-part receipt and completed phone status.
It uses local queue-transaction fixtures for the pending Platform APIs. It
does not replace the protocol replay's broader kernel-vs-Python parity run.


`TestSmokeReplayReachesCheckpoint` covers all three S01 assignments, S02's
durable cache-hit preparation, S08 release, and S09 expiry. Scripted retry
and lost-response steps only move the affected rows in the private replay
database. The comparator still treats exact database-clock instants as
insufficient evidence.

Pass `--final` to `local.sh` to exercise the Go session log and compare
published transcript text, speech seconds and paid vendor calls by route.
The candidate stages pinned synthetic PCM, admits the case's prepared chunks
through the production intake, then drives SQL claims, settlement and the
production Firestore writer. It reads final transcripts from the emulator and
counts logical document operations and top-level SQL statements in the script
window. By default `local.sh` still drives the decision-stream kernel.
