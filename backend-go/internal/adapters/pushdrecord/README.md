# pushdrecord

C2 implements the record producer barrier consumed by C3. The Go interface
uses `pushdrecord.SealOutcome` and `pushdrecord.Lease` (C3 may alias its local
`sealOutcome` and `tokenLease` to those types). `Lease.Seconds` is a float64,
matching Python's fractional-second configuration.

Construct one Store with the shared customer Firestore store and clock. Read
`/proc/stat` and `/proc/self/stat` once with the pod name and pass them to
`LinuxProducer`. The caller supplies the socket's own token and retains it
through drain. Only call `Abandon` once its writes have settled. An SDK error
can leave the outcome unknown, so the caller still owns the drain decision.

Read lease and seal settings from the same configuration as Python.
For an unpinned legacy recovery job, supply `Config.RecoveryPolicy` from the
admitting policy configuration. A missing policy fails the transaction before
any token or revision is written. Set `LedgerTTL` from the pipeline-ledger
settings and supply `ObserveSeal` for metrics as needed. The window writer
remains `pushdcustody` with its per-object precheck, postcheck, and generation
fence.

For the bidirectional Firestore test set `PUSHDRECORD_TEST_PYTHON` to the
backend's Python 3.11 interpreter and run
`scripts/with-firestore.sh go test -race ./internal/adapters/pushdrecord`.
