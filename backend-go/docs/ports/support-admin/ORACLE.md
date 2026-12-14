# Support Admin Slice 1 oracle

These results and commands refer to the original integration lane. See [WIRING.md](WIRING.md) for the scope of the unmounted port.

## Track B7 verification, 2026-12-12

Reviewed the 12 staged routes at `13db2e3e7a0` against Python on `origin/main` at
`b02d9b1cba6284985e6f42fb797dd66a87afb812`. The four public router files match
the recorder revision. The seven Slice 2 routes remain gated and the sixteen
IAM service routes remain in Python. All support providers used synthetic
credentials and local fixtures. No live Intercom or support requests were made.

| Python source under backend | Staged routes and effects checked |
| --- | --- |
| routers/support.py, utils/support_auth.py, database/support.py, utils/support_trace.py | Lookup and trace check supportData for every bearer. Both write support_actions and support_audit_log. Trace reads at most 51 metadata rows and returns 50. |
| routers/fair_use_admin.py, database/fair_use.py, database/serving_query_reads.py, utils/fair_use.py | Flagged, user and case write audits. Both status GETs can update state and delete a Redis stage key. The public lookup spends an IP limit. The aggregate reads at most 200 rows per plane. Case resolution projects at most two matches per plane to refuse ambiguous owners. Python takes the first match. |
| routers/feedback_admin.py, database/feedback.py, models/feedback.py | Report dates, report and context write audits. Dates have a 1–90 limit. Context resolves the owner before the deletion check and hydration. |
| routers/device_diagnostics.py, utils/other/device_diagnostics_storage.py, models/chunk_diagnostics.py, database/chunk_diagnostics.py | Both lookups write audits. Bundle reads recheck the ticket owner and path. Chunk reads inspect at most two documents, preserve expired-page cursors and expose only valid digest suffixes. |

| Check | B7 result |
| --- | --- |
| make vet, make arch, golangci-lint run ./... | Passed all three, zero lint issues |
| Race tests with local Firestore and Redis | 5 packages, 67 top-level tests, 122 passes including subtests, 0 skips and 0 failures |
| make parity-rerecord UNIT=support-admin | 35 recorded, 0 failures, 36/36 files byte-identical including the manifest |
| make parity UNIT=support-admin | 13/35 passed, 22 failed, 387 comparisons, 35 unexplained differences, 19 cases over cost, 0 errors, 0 uncovered rules and 0 stale sources |
| make parity-selftest UNIT=support-admin | 147/147 mutations and 8/8 token mutations detected |
| make parity-mutate UNIT=support-admin | Seed 1 generated 20 compiling mutants. The stock baseline stopped replay before any execution. |
| make parity-faults UNIT=support-admin | Inapplicable because the registry marks this unit non-recoverable |

Run the race command from backend-go. Package serialization isolates the Redis
fixture reset in cmd/parityd. The detector remains enabled inside every package.

```sh
./scripts/with-cloud.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -p 1 -count=1 -v ./internal/api/supportadmin ./internal/adapters/supportadminstore ./cmd/parityd ./tools/parity/...
```

HTTP status and body matched in 31/35 cases. The two missing-key cases now
match Python's 422, up from 11 to 13 complete matches. Four response differences
remain for required attribution, verified content access, required ticket and
deletion refusal. Fifteen more failures involve audit documents and cost alone,
and three involve only read budgets. One deletion refusal also incurs audit and
read costs. See the [pending expectations](requests/round-13-expectations.md).
No corpus or comparator changes were made. Production wiring remains gated as
described in [WIRING.md](WIRING.md). The shared corpus covers support bearer
refusal. Successful authenticated lookup and trace use local test ports.

## Historical Round 12 results

Round 12 base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`.
The lane fast-forwarded from `67d6cc0e650b1d8c9f2cc8a9e9cf8335b8042ef4`.
The recorder used Python source revision `47fed0a74c1be249ce67079dd9b46cd5310af4a7`,
recorder `port-goldens/1`, and harness digest `58981b0b233a`. The runs used local
Firestore and Redis. The mounted surface was the 12-route Slice 1 draft in
`parityd`. The shared serving gate for Support Admin and the Slice 2 gates
remain in effect.

The 35 live Python recordings exercise every Slice 1 route. They include
named and verified operator checks, missing and invalid credentials, target
deletion, read-time fair-use expiry, a private diagnostics lookup, both
chunk pages, and feedback report date and record reads. The lookup audit
fixture records a bearer refusal. The separate Firestore privacy test
checks an actual written legacy audit record.

| Check | Result |
| --- | --- |
| `make parity-record UNIT=support-admin` | 35 recorded, 0 failures |
| `make parity-rerecord UNIT=support-admin` | Reverse replay reproduced all 35 cases and manifest byte-for-byte, 36/36 identical |
| `make parity UNIT=support-admin` | 11/35, score 0.31, 35 executed, 0 errors, 39 comparator differences, 19 cases over the Python cost budget, 0 uncovered rules, 0 stale sources |
| `make parity-selftest UNIT=support-admin` | 147/147 detected, 0 missed. Token self-test 8/8 |
| `make parity-mutate UNIT=support-admin` | Seed 1 generated 20 compiling mutants. The stock baseline gate stopped replay before mutant execution |
| Diagnostic replay with the requested expectations | 35/35, score 1.00, 0 errors, 0 unexplained differences, 0 cost overruns |
| Diagnostic dual-oracle mutation replay | Seed 1 killed 17/20 (85%), 0 must-kill survivors. Parity replay killed 15 and package tests killed 2 |
| `go build ./...`, `go vet ./...`, `make arch`, `make lint` | Passed, 0 lint issues |
| `lanecheck` against the Round 12 integration pin | 0 violations |
| Firestore and Redis `-race -count=1` | Support Admin API, Support Admin Store and `cmd/parityd` passed |

The race command was
`./scripts/with-cloud.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 -v ./internal/api/supportadmin ./internal/adapters/supportadminstore ./cmd/parityd`.
It passed `TestAuditRecordsOnPinnedPlane/supportadmin-audit-no-args-digest`,
`TestAuditRecordsOnPinnedPlane/support-lookup-audit-no-email-hash` and the
Round 12 mount inventory test.

The remaining differences and exact fixture budgets are listed in the
[Round 13 Captain request](requests/round-13-expectations.md). The tracked
cases contain the recorder's Python outcomes. The isolated Go shell
performs and meters the approved audit and custody operations on the
emulator, including the two mandatory audit writes on each authorized
operator request. The official baseline still uses Python's budget.

The diagnostic used the frozen runner and the same seed-1 overlays against
a disposable copy with the exact requested response and audit outcomes and
read ceilings. Python's recorded responses and side effects were preserved
in that copy. The three surviving changes duplicated the legacy audit
call, duplicated Redis stage-cache invalidation, and removed the lookup
service-unavailable detail. The first and third require an authenticated
Support Lookup case through both recorders. Repeating the Redis delete is
idempotent and the case measures its final state.

All commands ran through `omi-heavy` on 2026-12-11.
