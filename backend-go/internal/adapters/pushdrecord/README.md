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

A newly sealed recording reports published audio when an entry names the owner
and recording. When absent, `WaitForProjection` rechecks that same seal after
successive waits of 15, 60 and 180 seconds. `TestProjectionWaitIsBoundedAndFenced`
measures three reads per check on the emulator, stops on a new seal, reopen,
discard, deletion or disabled sync and checks the account marker refusal.

`TestPythonLateCapture` reads the shared socket recorder's nine registration
cases. Each runs the same token twice on Firestore. The test compares the
recording, original job, recovery job, episode link and Home control, including
whether a retry rotates either version. It exercises disabled, shadow and
serving leases, earlier and current revisions, leased and committed outputs,
and existing partial coordinators. These cases have pinned policies. The
pre-policy fallback still requires the admission owner's resolver.

`updateRecording` mirrors `database/home_feed_writer.py` inside the producer's
fenced transaction. A conversation write that changes more than the session map
rotates its source version, removes cached list transcript fields and costs two
additional masked writes with no additional reads. The Go producer's inventory
marker also makes a token clear or renewal such a write. The ordinary Python
producer can update the session map alone.
