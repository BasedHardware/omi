# Action-items oracle

Round 9 integration base `08132ca50cdc4c366d2d6e3e55a9dea72c2f53aa`.
The 85 Round 9 Python recordings keep their original outcomes. Six additional cases were recorded against the same Python sources at `455c07b9e7d7`.

## Replay

```text
PARITY unit=action-items score=0.99 passed=90 total=91 failed=1 errors=0 unexplained=6 cost_over=0 rules_uncovered=0 stale=0 executed=91 comparisons=2682 python=455c07b9e7d7 harness=4dc67ce48a18
```

The cases that write a reorder carry `D1`. The comparator credits only the transaction's
metered deletion-marker read. Every other read stays in the comparison.

All 12 vector-routing cases pass. Parityd drains the real Postgres effects
worker before reading Firestore. Vector reconciliation uses each job's stable
operation identity and the recorder's synthetic index. The emulator records
route admission and settlement. The fixture verifies the journal before
accepting a provider mutation. The
production provider and remaining effect adapters are tracked in
[the effects request](requests/effects-job-family.md).

`action-items-conversation-delete` is the sole difference. Python recorded a
missing-body 422 from the description-based route. Round 9 assigns that route
to Conversations Write, so the action-items mount now returns 405. The Captain
must transfer the recording and update both manifests when Conversations
Write mounts the route. The full mutation gate requires that clean baseline.

## Verification

One `omi-heavy run --wait 5400` at `f3d4aeb261b3` passed the build, vet and
architecture checks, the API and adapter lint (0 issues), and their race tests with
local Postgres, Firestore and Redis. Lanecheck reported 0 violations against the
Round 9 base.

```text
SELFTEST unit=action-items mutations=11 cases=94 applied=407 detected=407 missed=0
```

The full source-mutation command generated 20 mutants and stopped before replay
because the retained conversation DELETE fixture keeps the baseline below 1.00.


A temporary archive of the verified head simulated the Captain's transfer by
excluding only that case from the Action Items manifest. The archive used the
same frozen harness and the other 90 Python recordings.

```text
PARITY unit=action-items score=1.00 passed=90 total=90 failed=0 errors=0 unexplained=0 cost_over=0 rules_uncovered=0 stale=0 executed=90 comparisons=2672 python=455c07b9e7d7 harness=4dc67ce48a18 mutants_killed=17/20
```

Zero must-kill mutants survived. The three survivors duplicated queue opening,
the task link check, or activation. This diagnostic measures the corpus
sensitivity after transfer. The checked-in full gate still stops at 90/91.

## Corpus

91 `parity-case/v1` files (floor 40), under `parity/corpus/action-items/`. The
recorder owns each `then` and the manifest. Requests use synthetic accounts and
IDs. Fixture IDs on disk have the `action-items-` prefix.

The Go corpus test uses the same emulator fixtures to check the owned handlers and the removed DELETE mount. The live replay compares the HTTP
response, Firestore changes, provider effects and metered cost with Python.

| Rule id | Cases | What it covers |
| --- | --- | --- |
| `action-items.list`, `.rank`, `.paginate`, `.client` | 17, 4, 1, 1 | cache validators, Unicode ETags, reversed due range, default order, each `completed` bucket, conversation, created and due ranges, limit and offset with `has_more`, limit over 500, backwards range, locked description truncated, malformed row skipped, the stale Windows client |
| `action-items.get`, `.normalize`, `.project` | 10, 2, 3 | full row, old row with no `completed`, string timestamps, malformed row, missing, soft-deleted, locked, plain and enhanced owners |
| `action-items.access` | 10 | missing, soft-deleted and locked on get, update, delete and share |
| `action-items.create`, `.due`, `.source`, `.idempotency` | 12, 4, 2, 2 | minimal, due instant, naive `due_at`, `due` against `due_at`, status against `completed`, source conversation visible and missing, the same title twice with no key, a retried key |
| `action-items.batch-create` | 3 | two rows, empty, one invalid row |
| `action-items.update`, `.lifecycle` | 10, 1 | trimmed description, set or clear due, complete by status, unchanged, null description, no known field, missing, locked |
| `action-items.toggle` | 5 | complete, reopen, already complete keeps its first time, missing query, shared completion |
| `action-items.reorder`, `.sync` | 5, 3 | basic, numeric strings, missing and no-op ids, indent out of range; mixed, clears due, empty |
| `action-items.delete`, `.batch-delete`, `.conversation-delete` | 3, 5, 1 | missing, locked, basic, missing ids reported, locked refused, no ids |
| `action-items.ids`, `.pending-sync`, `.search` | 2, 1, 2 | census, one bucket; sync rows; search validation |
| `action-items.conversation-items`, `.gate`, `.conversation-count` | 4, 3, 2 | visible, missing, deleted and locked conversation; counts and empty counts |
| `action-items.share`, `.shared`, `.accept` | 3, 1, 2 | missing item, locked item, too many; unknown token; missing and unknown token |
| `action-items.validation` | 16 | 422 location and type on every body and query contract |
| `action-items.fence` (D1) | 4 | create, update, batch update and batch delete for an owner being deleted |
| `action-items.effects` (D2), D7 | 3, 1 | the effects after quiesce for create, delete and a shared completion; one embedding per request identity |

A case can carry several rule ids, so the counts add to more than 91.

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
