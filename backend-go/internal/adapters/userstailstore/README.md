# User tail store

| Contract | Tests |
|---|---|
| Settings, scoped sample removal and consent | `TestProfile`, `TestPeople` |
| Protection and billing writes | `TestMigration`, `TestBilling` |
| Owner deletion races | `TestFence` |
| Preference and expiring demand | `TestRedis` |
| OIDC and export response | `TestCallbackAndExport` |
| Cutover projection, budget conflicts and encrypted evidence | `TestControl`, `TestBudget`, `TestConcurrentChoice`, `TestEvidence` |
| Validation and authentication | `TestValidation` |
| All user admissions | `TestAllAdmissions` |
| Individual batch task, dispatch generation, gate, journal, cursor and shadow reconciliation | `TestPurgeParity` |
| Refuse a dispatch after an account enters deletion | `TestPurgeAccountFence` |
| Account admission, restore conflicts and wipe eligibility | `TestAccountActions` |
| Isolated callbacks and recovery writes stay off production | `TestDeletionOutsideProduction` |

### Isolated purge replay

Only the test composition connects BatchPurger to the full userstail unit. No command
selects this callback. See the [state table](../../api/userstail/README.md).
The recorder uses a dedicated database and emulator project. Run from backend
with the locked Python environment plus psycopg-pool installed.

```sh
../backend-go/scripts/with-postgres.sh ../backend-go/scripts/with-firestore.sh ../backend-go/scripts/with-redis.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens.deletion
```

The recorder invokes the real HTTP route with synthetic verified identity claims,
uses the Firestore operation meter and captures every document and all four
jobstore tables. Random token values are normalized. An injected Postgres trigger
interrupts the first namespace. A second request at WAL listing observes the live
claim. A two-member scan checks both tombstones and arm revisions at each checkpoint.
The shared segment case tests association with both journals. The recorder also
inserts a pending upload during WAL listing and revisits it after the deadline.
The zero-budget cases force one new checkpoint even on a resumed cursor.
A late Postgres insert between passes tests removal, refresh and preservation
of unrelated rows. A folded cursor commits its rewind before clearing records.
The replay checks both namespaces and a separate job's journal.

Replay the recorded cases from backend-go with

```sh
./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 -v ./internal/api/userstail ./internal/adapters/userstailstore ./internal/adapters/accountreadsstore
```

### Scope and measured costs

The test composition covers individual jobs, sealed scans, lease takeover,
delayed owner batches, checkpoint handoff, held work, local and versioned
audio, scheduling queues, capture aliases, capacity, binding retirement and
shadow reconciliation. Python uses LocalBucket for archives. Both SDKs use
loopback servers for versioned chunks. Replay compares the order of deletes,
generation preconditions, remaining objects and gate state. Notice cases
record the request bodies and require HTTP 204, including the retry of a
partially acknowledged group. The identities and audiences are synthetic.

Leave the runner outside command composition. Accepted erasure stops before
its cascade. Production cohort selection for nonempty owner copies, session
scope checks, deployment switches, extended gate deadlines and credential
wiring remain open. The replay assumes the two shadow namespaces are
configured. A production executor would need to resolve those at startup.

The recorder counts Firestore operations through the Python meter. The Go test
logs docstore accounting before inspecting the resulting documents. These are
fixture counts with both shadow stores configured. The two meters need not
represent identical billing units. Go checks the deletion marker on fenced
transactions and uses separate owner queries for the artifact union.

| Replay | Python reads | Go reads | Successful units | Python scheduled waits |
|---|---:|---:|---:|---:|
| Empty owner with tombstone | 113 | 152 | 2 | 5.2 s |
| One artifact and one projection | 132 | 182 | 4 | 6.4 s |
| 107 matching dependents | 498 | 779 | 14 | 12.4 s |
| Sealed pair | 299 | 364 | 5 | 7 s |
| One late mirror copy | 133 | 183 | 4 | 6.4 s |
| Same-kind gate timeout | 101 | 177 | 0 | 30 s |

Each released unit yields 600 ms. The recorder counts these yields without
sleeping. It also records the two-second sleep between Postgres passes
once per configured namespace. Go checks both counts on each delivery.
Same-kind contention for batch units adds up to 30 seconds per
acquisition, with 100, 200, 400 and then 500 ms polls capped by the remaining
budget. The timeout case uses a virtual clock and records 62 waits. The release
case fixes random jitter at 50 ms for comparison. The table excludes RPC,
executor queue and retry latency. The traffic sample gives 38.33 seconds per request
(233 hours over 21,884 requests). The breakdown of that mean requires
production traces or per-phase histograms.

The first optimization to measure is fetching result references in one
Firestore get_all per discovery page in batch_pipeline_conversation_purge.py.
Map by document ID and preserve iteration order, budget checks and checkpoints.
This reduces sequential RPCs while leaving the document count unchanged.
Retain the yield for foreground deletion and the second shadow pass until
every mirror writer is known to take the purge barrier.

### Isolated account replay

TestAccountActions runs the recovery HTTP policies and the task callback against
the same Python recorder, a dedicated Redis process and a fresh emulator project.
Provider boundaries record ordered billing, session, credential and enqueue calls.
The recorder fixes the UUID streams for job and receipt keys. It normalizes
opaque memo tokens and server commit times. The grace deadline and ninety-day
operation receipt expiry are compared exactly. No provider clients are wired.

Ten transition cases and six evidence cases pin outstanding differences
separately. They are excluded from the match count. Admission creates a new
intent and privacy epoch together through Fenced. Restoring or promoting a live grace marker, recording a failed
dispatch and claiming actionable wipes need the same atomic privacy projection
and receipt within ChangeDeletion. That API exposes only marker and gate changes.
Keep Python in charge of all three routes until the authority transaction,
provider work, queue evidence and wipe planes are complete. TestDeletionOutsideProduction
checks the route files and apid template.

Read counts from the same meters are 7 Python and 7 Go for immediate admission,
9 and 11 for grace admission, 2 and 4 for expired restore, and 2 and 4 for a
running wipe. The status route in account-reads fetches three documents.
