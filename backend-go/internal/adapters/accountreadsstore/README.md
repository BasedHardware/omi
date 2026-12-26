# Account reads store

The owner's account reads behind the `account-reads` unit. Each method makes one direct
document read per read Python makes, never a fenced transaction: the shell's deletion gate
has already run, and a fenced read would add a second marker read. The tests replay replies
recorded from Python (`scripts/parity/account_reads_oracle.py`) on the Firestore emulator:
`scripts/with-firestore.sh go test ./internal/adapters/accountreadsstore`.

| Rule | Tests |
|---|---|
| Cutover control projects `users/{uid}/account_cutover/state` as Python does; a malformed document is a retryable 503 | `TestControlParity` |
| Control is 401 without a credential, 403 for a deleting account, 200 for a migrating one | `TestControlGates` |
| Deletion status reads the marker and both loss summaries (3 reads) and answers as `account_deletion_status`, also for a deleting account | `TestDeletionParity` |

`TestDeletionStatusHTTPParity` replays the full Python HTTP responses recorded on the
Firestore emulator by `parity.port_goldens.deletion`, including recovery authentication.
