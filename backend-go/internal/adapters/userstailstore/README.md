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

### Isolated purge replay

Only the test composition connects BatchPurger to the full userstail unit. No command
selects this callback. See the [state table](../../api/userstail/README.md).
The recorder uses a dedicated database and emulator project. Run from backend
with the locked Python environment plus psycopg-pool installed.

```sh
../backend-go/scripts/with-postgres.sh ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens.deletion
```

The recorder invokes the real HTTP route with synthetic verified identity claims,
uses the Firestore operation meter and captures every document and all four
jobstore tables. Random token values are normalized. An injected Postgres trigger
interrupts the first namespace. A second request at WAL listing observes the live
claim. A receipt inserted at that same boundary stays owed until a later pass.

### Scope and measured costs

Keep the callback out of command composition. Replay covers individual jobs,
delayed passes, rearming, leases, held and missing work, local chunk deletion,
mixed intakes, binding retirement and interrupted shadow reconciliation.
The test archive is empty and provider notices are local acknowledgements.
Accepted erasure stops at preflight. Shared scans, active queue edits, live
cohort projection, remote object generations, uncertain remote gate recovery
and provider delivery still need implementations and independent comparisons.
Account intent, cancellation and wipe delivery stay in Python.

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
| Same-kind gate timeout | 101 | 177 | 0 | 30 s |

Each released unit yields 600 ms. The recorder counts these yields without
sleeping. Each configured shadow reconciliation sleeps two seconds between
passes, once per namespace. Same-kind contention adds up to 30 seconds per
acquisition, with 100, 200, 400 and then 500 ms polls capped by the remaining
budget. The timeout case uses a virtual clock and records 62 waits. The release
case fixes random jitter at 50 ms for comparison. The table excludes RPC,
executor queue and retry latency. It cannot apportion a production average.

The first optimization to measure is fetching result references in one
Firestore get_all per discovery page in batch_pipeline_conversation_purge.py.
Map by document ID and preserve iteration order, budget checks and checkpoints.
This reduces sequential RPCs while leaving the document count unchanged.
Retain the yield for foreground deletion and the second shadow pass until
every mirror writer is known to take the purge barrier.
