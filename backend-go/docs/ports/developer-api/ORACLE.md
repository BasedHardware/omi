# Developer API Slice 1 Python oracle

Round 12 integration `1961f51dd5922cf59c8846f17ddfb2c3e11849f0` fast-forwarded
the lane's `70cce652a328dca8b64bd6ff246ad41c411d74c4`. The local Python app
recorded all 29 staged cases and 22 additional cases against Firestore Emulator
and the recorder's FakeRedis. The manifest pins Python source
`428ff7a588aaa7ec03f9255dfdb43cd52c6ed636`. The Go replay used harness
`58981b0b233a`.

## Round 13

The lane fast-forwarded to published integration `4eea163ae93f5d84aabd7a75c7ad367708a26f55`.
The stock replay started at 46/51. It includes the integration branch's D1
transaction-marker allowances.

| Check | Result |
| --- | --- |
| Standard Go replay | **47/51 (0.92)**, 0 harness errors, 9 unexplained differences, 2 cost overruns, 0 stale files and 0 uncovered rules |
| Comparator self-test | **215/215 (100%)** and 8/8 token checks |
| Dual-oracle mutation gate, seed 1 | 20 planned, 0 executed, 0 must-kill planned. The gate requires 51/51 on the unmutated draft before it can score. |
| `go build ./...`, `go vet ./...`, `make arch`, `make lint` | Passed, 0 lint issues |
| Firestore/Redis `-race` | Passed for `internal/api/developer/...`, `internal/adapters/devapistore`, `cmd/apid` and `cmd/parityd` |

The screen reader emits and accepts the released Python cursor envelope. Its
Firestore scan uses the authenticated owner, admitted filters, and the cursor's
timestamp and document ID. The emulator test compares the emitted cursor against
the Python encoder for a dated page with a Unicode app name, then replays that
cursor across rows with the same timestamp.

The Developer conversation list now emits the clamped effective limit. Four cases
still need shared or sibling code before the official mutation gate can score.

| Case | Owner and minimum change |
| --- | --- |
| `developer-api-conversations` | gp-21 and the Captain. The sibling reader must expose lookahead/budget progress and the card resume cursor. Pass that metadata through `cmd/internal/staging/developer.go` to produce `X-Omi-Has-More` and the applicable continuation header. The projected rows can exclude locked or malformed entries, so their count cannot establish whether the scan is exhausted. |
| `developer-api-memories` | gp-23 and the Captain. Provide the canonical default-visible page port with category filtering, the bounded window and versioned cache. Replace the shared staging reader's 503 stub with that port. The published `memorystore` implements review detail only. |
| `developer-api-missing-conversation` | gp-21. In `conversationviews.readOwnerRow`, read the conversation first and return the same 404 if the document is absent. For an existing visible candidate, keep the tombstone check in the same fenced read before returning it. This removes one billed read on an absent row and preserves tombstone suppression. |
| `developer-api-profile-unknown-parameter` | gp-01. Expose the request's query names on `apix.Input`. The Developer handlers can then reject unknown names after admission and before content reads, preserve the released cache-buster exemptions, and report the count of ignored names on compatibility list routes. |

## Round 12 verification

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

The missing conversation response matches Python's 404. The parityd mount
uses the Developer Firebase bearer contract. The [Round 12 Captain handoff](requests/round-12-expectations.md)
records the original five-failure diagnosis and the shared wiring required before
rollout. The stock OpenAPI export also stops in the frozen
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

Run from `backend-go` through `/Users/david/workspace/omi-workspace/bin/omi-heavy run --`.
On the Studio, put `/opt/homebrew/opt/openjdk@21/bin` on `PATH` for emulator runs.
The Firebase SDK uses Auth Emulator mode for the synthetic inventory success
cases. The loopback setting selects that SDK mode and the cases use a fixed demo
project and synthetic identity.

```sh
env FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099 FIREBASE_AUTH_PROJECT_ID=demo-parity-developer-auth make parity-record UNIT=developer-api
env FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099 FIREBASE_AUTH_PROJECT_ID=demo-parity-developer-auth make parity-rerecord UNIT=developer-api
make parity UNIT=developer-api
make parity-selftest UNIT=developer-api
make parity-mutate UNIT=developer-api SEED=1
./scripts/with-cloud.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 ./internal/api/developer/... ./internal/adapters/devapistore ./cmd/apid ./cmd/parityd
./scripts/parity.sh lanecheck -base 4eea163ae93f5d84aabd7a75c7ad367708a26f55 -head HEAD -unit developer-api
```

The D1 diagnostic used a separate directory with the same recorded cases and
`D1` added to their rule lists. Replaying with `-held-out <directory>` reported
46/51. No GCP tier or production service was used.
