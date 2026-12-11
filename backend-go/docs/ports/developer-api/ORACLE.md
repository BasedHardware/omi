# Developer API Slice 1 Python oracle

Round 12 integration `1961f51dd5922cf59c8846f17ddfb2c3e11849f0` fast-forwarded
the lane's `70cce652a328dca8b64bd6ff246ad41c411d74c4`. The local Python app
recorded all 29 staged cases and 22 additional cases against Firestore Emulator
and the recorder's FakeRedis. The manifest pins Python source
`428ff7a588aaa7ec03f9255dfdb43cd52c6ed636`. The Go replay used harness
`58981b0b233a`.

## Verification

| Check | Result |
| --- | --- |
| Python recording | 51 cases covering all 17 GET routes, including authenticated 200s for all three Firebase inventory routes |
| Reverse re-record | 52/52 files byte-identical, including the manifest |
| Standard Go replay | **33/51 (0.65)**, 18 failed, 0 harness errors, 11 response differences, 17 cases over the read ceiling, 0 stale files and 0 uncovered rules |
| D1 diagnostic replay | **46/51 (0.90)** after crediting metered transaction marker reads on scratch copies of the corpus. No change to the stock case rules or expectations. |
| Comparator self-test | **215/215 (100%)** and 8/8 token checks |
| Dual-oracle mutation gate, seed 1 | 20 planned, 0 executed. The runner requires a fully passing baseline and skipped scoring. The plan contained 0 must-kill mutants. |
| `go build ./...`, `go vet ./...`, `make arch`, `make lint` | Passed, 0 lint issues |
| Firestore/Redis `-race` | Passed for `internal/api/developer/...`, `internal/adapters/devapistore`, `cmd/apid` and `cmd/parityd` |
| `lanecheck` | 0 violations |

The recorder observed the deletion and scope refusals before their seeded rate
buckets, the aggregate refusal before the per-route bucket, and matching 429
shapes for the aggregate, list and transcript buckets. Charged FakeRedis keys
expire when the recorder restores the real clock. Redis readbacks assert
unspent buckets. Response status, body and retry headers assert the charged
bucket's refusal.

The missing conversation response now matches Python's 404. The parityd mount
uses the Developer Firebase bearer contract and a screen cursor key long enough
to exercise the screen views. The [Captain handoff](requests/round-12-expectations.md)
lists the five remaining failures after the D1 diagnostic and the shared wiring
required before rollout. The stock OpenAPI export also stops in the frozen
recorder because `write_openapi` omits the required `unit` argument to
`_hermetic_app`.

## Credential read budgets

The Python counts instrumented only `GET` operations for the credential and
revocation keys and `EVAL` for the atomic fill during the live requests. The Go
emulator test `TestScopesFromFirestoreAndRedis` asserts the same auth-only
budgets and checks the miss's one Firestore query and one durable update.

| Calling-key case | Python auth Redis GET / Lua | Go auth Redis GET / Lua | Whole-request Python Firestore reads / writes |
| --- | --- | --- | --- |
| `scopes-cache-empty` | 4 / 0 | 4 / 0 | 2 / 0 |
| `scopes-firestore-empty` | 5 / 1 | 5 / 1 | 3 / 1 |

## Reproduce

Run from `backend-go` through `/Users/dazheng/workspace/omi/bin/omi-heavy run --`.
The Firebase SDK uses Auth Emulator mode for the synthetic inventory success
cases. The loopback setting selects that SDK mode and the cases use a fixed demo
project and synthetic identity.

```sh
env FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099 FIREBASE_AUTH_PROJECT_ID=demo-parity-developer-auth make parity-record UNIT=developer-api
env FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099 FIREBASE_AUTH_PROJECT_ID=demo-parity-developer-auth make parity-rerecord UNIT=developer-api
./scripts/parity.sh run -unit developer-api
make parity-selftest UNIT=developer-api
make parity-mutate UNIT=developer-api SEED=1
./scripts/with-cloud.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 ./internal/api/developer/... ./internal/adapters/devapistore ./cmd/apid ./cmd/parityd
./scripts/parity.sh lanecheck -base 1961f51dd5922cf59c8846f17ddfb2c3e11849f0 -head HEAD -unit developer-api
```

The D1 diagnostic used a separate directory with the same recorded cases and
`D1` added to their rule lists. Replaying with `-held-out <directory>` reported
46/51. No GCP tier or production service was used.
