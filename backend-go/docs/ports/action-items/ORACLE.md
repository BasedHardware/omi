# action-items: oracle

Status when this was written (2026-12-11, lane `gp-16-actionitems`): **the corpus is unrecorded.**
This branch has merged `origin/go-port/integration` at `f4964a99740` (merge round
2026-12-10T2352Z). That commit holds `parity/units.json` and `cmd/apid`; it holds no harness (`make parity`, `parity-record`,
`parity-selftest` and `parity-mutate` are not Makefile targets, `docs/port-lane.md` and
`cmd/parityd` do not exist). So no case here has a `then`, no `PARITY` line exists for this
unit, `cmd/parityd/unit_action-items.go` is not written, and nothing below claims a
comparison with Python.

## What was verified, by layer

| Layer | What | Result |
| --- | --- | --- |
| Compiled | `go build ./...`; `go build -o /dev/null ./cmd/apid`; `go vet` on the family, the adapter and `cmd/apid` | clean |
| Mounted | `apid -print-routes` and `-print-env` with a locally generated `cmd/apid/units_gen.go` (not committed: the integration lane owns it) | 19 routes and 7 environment keys listed |
| Structure | `make arch` | clean: 0 problems |
| Lint | `make lint` (whole module, through `omi-heavy`) | 33 findings module-wide at `840469ec250`. In this lane's paths: 15 `unused` in `cmd/apid/mount_actionitems.go`, which stay until integration regenerates `units_gen.go` and something calls `mountActionitems`; and one `govet` shadow in `actionitemstore/write.go`, renamed afterwards (the linter on the two packages alone then reports 0 issues). The other 17 are in files this lane does not own: `internal/api/edge/rules` (8), `internal/platform/apix` and its `rules` and `apitest` (9) |
| Unit | `internal/api/actionitems/rules` (38 tests, including the two contract vector files below), `internal/api/actionitems` (12 tests on scripted ports) | pass, `-race` |
| Emulator | `internal/adapters/actionitemstore` (48 tests on the Firestore emulator, real Postgres and real Redis, `-race`): the store, the effects protocol, the races, and all 19 routes driven through `actionitems.Unit` over the real adapter | pass: `ok … 19.955s` at `840469ec250`, 2026-12-11T00:45Z. Two things came after that run and were compiled, vetted and unit-tested but not run again on the emulator: the variable rename above, and the merge of integration at `f4964a99740`, which under `internal/platform` and `internal/queue` adds only four new `docstore` files (`global_read*.go`, `global_tx*.go`) that this unit does not call |
| Oracle | none | not run: no harness |

Commands, from `backend-go/`:

```
go test -race -count=1 ./internal/api/actionitems/...
~/workspace/omi/bin/omi-heavy run -- ./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 ./internal/adapters/actionitemstore/...
```

Vector parity: `TestWireVectorsDecodeAsTheBackendContractSays` reads `contracts/parity/wire_action_item.json`
and `TestDueBucketVectorsHoldForBothModels` reads `contracts/parity/task_due_buckets.json`, both
unchanged from the repository root (`rules/read_test.go`).

## Corpus

85 `parity-case/v1` files in `parity/corpus/action-items/` (floor: 40), each a `given` and a
`when` with `"then": null`, `"expect_go": null` and `"python": null`. Accounts and ids are
synthetic (`uid-test-1`, `uid-test-2`, `ai-*`, `conv-*`). Two Go tests stand in for the
harness until it lands:

- `TestTheCorpusIsWellFormedUnrecordedAndUsesOnlySyntheticAccounts` reads every file: schema,
  unit, a rule list, a null `then`, a parseable clock, every stored path under a `uid-test-`
  account, and exactly one expected Go status per case.
- `TestTheGoHalfOfEveryCorpusCaseAnswersWithItsExpectedStatus` seeds each case's `given` into
  the emulator, sends its `when` through the unit's handlers and compares the HTTP status with
  a table in the test (`goStatus`). That table is Go's own expectation, typed by this lane; it
  is **not** a recorded Python answer and no body is compared.

| Rule id | Cases | What it covers |
| --- | --- | --- |
| `action-items.list`, `.rank`, `.paginate`, `.client` | 13, 1, 1, 1 | default order, each `completed` bucket, conversation, created and due ranges, limit and offset with `has_more`, limit over 500, backwards range, locked description truncated, malformed row skipped, the stale Windows client |
| `action-items.get`, `.normalize`, `.project` | 10, 2, 3 | full row, old row with no `completed`, string timestamps, malformed row, missing, soft-deleted, locked, plain and enhanced owners |
| `action-items.access` | 10 | missing, soft-deleted and locked on get, update, delete and share |
| `action-items.create`, `.due`, `.source`, `.idempotency` | 12, 3, 2, 2 | minimal, due instant, naive `due_at`, `due` against `due_at`, status against `completed`, source conversation visible and missing, the same title twice with no key, a retried key |
| `action-items.batch-create` | 3 | two rows, empty, one invalid row |
| `action-items.update`, `.lifecycle` | 9, 1 | trimmed description, clear due, complete by status, unchanged, null description, no known field, missing, locked |
| `action-items.toggle` | 5 | complete, reopen, already complete keeps its first time, missing query, shared completion |
| `action-items.reorder`, `.sync` | 4, 3 | basic, missing and no-op ids, indent out of range; mixed, clears due, empty |
| `action-items.delete`, `.batch-delete`, `.conversation-delete` | 3, 5, 1 | missing, locked, basic, missing ids reported, locked refused, no ids |
| `action-items.ids`, `.pending-sync`, `.search` | 2, 1, 2 | census, one bucket; sync rows; search validation |
| `action-items.conversation-items`, `.gate`, `.conversation-count` | 4, 3, 2 | visible, missing, deleted and locked conversation; counts and empty counts |
| `action-items.share`, `.shared`, `.accept` | 3, 1, 2 | missing item, locked item, too many; unknown token; missing and unknown token |
| `action-items.validation` | 16 | 422 location and type on every body and query contract |
| `action-items.fence` (D1) | 4 | create, update, batch update and batch delete for an owner being deleted |
| `action-items.effects` (D2), D7 | 3, 1 | the effects after quiesce for create, delete and a shared completion; one embedding per request identity |

A case can carry several rule ids, so the counts add to more than 85.

Open points the first recording will settle:

- The test principal is written `Bearer <test admin key>uid-test-1`, copied from the merged
  `parity/corpus/folders/`; the harness guide may want another placeholder.
- A body that is not JSON: Go answers the shell's `bad_json` 422 with offset 0 (integration's
  answer); Python's `loc` carries the byte offset.
- 422 locations inside `due` and `provenance`: Go reports the field (`["body","due"]`); pydantic
  reports the nested path and one entry per failed union member. No case sends a malformed
  nested value yet; add them once the recorder shows the exact shape.
- Datetime query parameters: Go accepts RFC 3339 with or without an offset and a date alone.
  Pydantic also accepts a Unix number. Not covered by a case.
- A batch create of more than 400 rows: Go answers 422 `too_long` before any write
  (`rules.MaxCreateBatch`); the Python route has no length rule and fails inside its
  400-write transaction. Not covered by a case (the body would be the fixture).
- A row the response contract cannot hold (`get-malformed-row`, `list-skips-malformed-row`):
  Go answers 404 for the single read and leaves it out of a list. What Python answers for the
  same seed is for the recorder to say.
- `shared-unknown-token`, `accept-unknown-token`: Go lower-cases and trims nothing; the token
  is used as sent.
- Timestamps: Go serves UTC with a `Z` suffix and six fractional digits only when the
  microseconds are not zero (`wire.go: stamp`), the form the response model gives a Firestore
  timestamp. A recorded body will confirm it for every field.
- Routes 18 and 19 (`GET /v1/action-items/shared/{token}` with a real share, and accept) answer
  503 `share_read_unavailable` in Go until `requests/share-grant-read.md` is met; the two
  unknown-token cases are the only share-read cases whose Go answer can match Python today.
- A task that names a goal or workstream answers 503 `links_unavailable` until a `Links` adapter
  exists (`requests/links-in-transaction.md`); no corpus case names one.

## Cost table

Measured against Python: none (no harness, so no `cost_over`). Designed costs are in
`DESIGN.md` "Cost per unit". Measured on the emulator by this lane's own tests, in billed
documents as `ListResult.Documents` reports them:

| Read | Seed | Billed |
| --- | --- | --- |
| Default list, every row stores `completed` | 2 open, 1 completed, limit 50 | 5: 2 open, 2 count reads, 1 completed; no compatibility scan |
| Default list, one row with no `completed` | the same plus one old row | 9: the scan of 4 runs as well |
| Default list, budget of 3 documents | the same | stops after the counts, `truncated: true` |
| List of 601 from 620 open rows | 620 open rows | at least 620 and at most 2 × (601 + 32) |

(`TestTheDefaultListScansForOldRowsOnlyWhenTheCountsSayOneExists`,
`TestListReadsABucketLargerThanOneScanPage`, `TestListStopsAtItsDocumentBudgetAndSaysSo`.)

Known to differ from Python until a request is met: date-ordered scans need the tie-break
decision in `requests/docstore-scan-order.md`; every fenced read adds the marker read `m`.

## Concurrency tests for the fence row

On the Firestore emulator, `internal/adapters/actionitemstore/race_test.go` and
`store_test.go` and `http_test.go`:

- `TestNoWriteCommitsAfterTheDeletionMarkerDoes`: writers run against an owner while the
  deletion marker is written; every write that returns success committed before the marker,
  and none is visible after it that was not.
- `TestAWriteForADeletingOwnerIsRefusedByTheStoreAndWritesNothing` and
  `TestEveryWriteRouteRefusesADeletingOwnerAndWritesNothing`: each store write and each of the
  write routes returns `docstore.ErrOwnerDeleting` and leaves Firestore and the effects queue
  as they were.
- `TestAnUpdateRacingARetirementNeverWritesOntoTheRetiredItem`: an update through the route
  handler races a soft delete of the same item; the update either lands first or is refused,
  and never lands on the retired row.
- `TestCompleteRacingDeleteLeavesNoDocumentAndNoError`: a completion races a hard delete; the
  document is gone afterwards and neither caller sees a server error.

## Mutation runs (by hand)

Both ran in a scratch copy of `backend-go/` outside the repository (`rsync` to a temporary
directory, mutate, run, delete); the working tree was not touched.

**1. Skip the fence** (2026-12-11). `docstore.Blocks` was changed to return false for every
marker, so no fenced transaction refuses a deleting owner. Run: the three fence tests and the
corpus test. Result: **killed.**

- `TestAWriteForADeletingOwnerIsRefusedByTheStoreAndWritesNothing` failed: create, batch
  update, delete and read for a deleting owner returned no error.
- `TestEveryWriteRouteRefusesADeletingOwnerAndWritesNothing` failed.
- `TestTheGoHalfOfEveryCorpusCaseAnswersWithItsExpectedStatus` failed on exactly the four D1
  cases (`d1-create-deleting-owner`, `d1-update-deleting-owner`,
  `d1-batch-update-deleting-owner`, `d1-batch-delete-deleting-owner`): each answered 200.
- `TestNoWriteCommitsAfterTheDeletionMarkerDoes` printed no result: the package ran to Go's
  10-minute test timeout (`FAIL … 600.631s`). Its writers loop until the store refuses them,
  and with the fence off nothing ever does. The run kept only result lines, so the timeout
  panic itself is not in the log.

**2. Skip the in-transaction access check** (2026-12-11). In `mutateOne`
(`internal/api/actionitems/write.go`) the decision inside the transaction was reduced to
"the document exists", which is the shape of the Python route: validity is judged on the read
before the write. Run: `TestAnUpdateRacingARetirementNeverWritesOntoTheRetiredItem`. Result:
**killed.** All 24 rows failed with `description "renamed", but it was retired as "original":
an update landed on a retired row`.


`make parity-mutate UNIT=action-items` was not run: the target does not exist.
