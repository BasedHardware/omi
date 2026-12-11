# Action-items oracle

Round 8 integration base `cb8d679e2d48898016d15ca0f98250a8a696b72d`. The parity factory
mounts the unit through the shared HTTP shell and uses Firestore, Redis, and the
Postgres queue for admission. The effects worker remains a separate wiring request.
The captain owns the [registry entry](requests/parityd-registration.md).

## Verification

| Layer | Result |
| --- | --- |
| Compile and structure | `go build ./...`, `go vet ./...`, `make arch`, and `make lint` passed with the Round 8 registration. Lint reported 0 issues. |
| Race and emulator tests | Passed across the API, rules, and adapter with Postgres, Firestore and Redis required. |
| Lane scope | `tools/parity lanecheck` reported 0 violations against Round 8. |
| Contract vectors | The rules tests ran `contracts/parity/wire_action_item.json` and `contracts/parity/task_due_buckets.json` unchanged. |

## Live Python comparison

`make parity-record UNIT=action-items` recorded 84 cases. The final case recorded
with a loopback Firebase Auth emulator and `CASE=action-items-d2-toggle-shared-completion-notifies-once`.
All 85 outcomes are in the manifest. The recorder used Python sources at
`455c07b9e7d7`.

```text
PARITY unit=action-items score=0.82 passed=70 total=85 failed=15 errors=0 unexplained=19 cost_over=3 rules_uncovered=0 stale=0 executed=85 comparisons=2215 python=455c07b9e7d7 harness=72628dd696db
SELFTEST unit=action-items mutations=8 cases=87 applied=376 detected=376 missed=0
```

Replay used `./scripts/with-postgres.sh make parity UNIT=action-items` with the captain’s
registration and only the action-items factory mounted. Seeded document IDs
and the single-delete response header match. The harness's `validation-message` rule
compares validation locations and types while allowing framework wording and
input echoes to differ.

| Remaining cases | Difference |
| --- | --- |
| 12 write cases | Python changes vector routing state. The Go adapter admits an effects job and the worker needs [wiring](requests/effects-job-family.md). |
| `action-items-conversation-delete` | The mounted Python route contract and the lane handler differ. Python dispatches to the conversations router’s description-based delete and rejects a missing body. Go dispatches to the action-items bulk delete. The Captain needs to resolve route ownership. |
| `action-items-reorder-basic`, `action-items-reorder-missing-and-noop` | Go reads four documents in each fixture, down from five in the mixed case. Python reads three. Fieldless entries require no lookup. The remaining reads screen the writes and enforce the transaction fence. |

The malformed-row GET now matches Python’s plain-text 500 via the shell’s stream output.
The shell attributes streamed output to the handler’s normal response reason.

Round 8 contains no approved departures for the remaining cases. The Captain owns
`expect_go` changes. Source mutation requires a clean replay, so it remains pending.
The earlier targeted Go mutation results remain below.

## Corpus

85 `parity-case/v1` files (floor 40), under `parity/corpus/action-items/`. The
recorder owns each `then` and the manifest. Requests use synthetic accounts and
IDs. Fixture IDs on disk have the `action-items-` prefix.

The separate Go corpus test seeds the same fixtures on the emulator and checks
the handler status against its own table. The live replay compares the HTTP
response, Firestore changes, provider effects and metered cost with Python.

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

## Cost table

Designed costs are in `DESIGN.md` under “Cost per unit.” The adapter tests measure
billed documents as `ListResult.Documents` reports them:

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

**2. Skip the in-transaction access check** (2026-12-11). The Go mutant accepted any
existing document in the transaction. Run: `TestAnUpdateRacingARetirementNeverWritesOntoTheRetiredItem`. Result:
**killed.** All 24 rows failed with `description "renamed", but it was retired as "original":
an update landed on a retired row`.
