# Support Admin Slice 1 oracle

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
