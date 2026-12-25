# Oracle for `messaging_cleanup`

The original Python recording ran on m5-mbp on 2026-12-11 from 00:41:59Z to 00:44:48Z
at `e9e08bd04a0830f85bf77a0f7e02686989cde551`, with local Postgres and Firestore.
Slice 2 replays those recordings on m1-mac-studio with H7 from `86d97bfbbd99`.

## Layers and what each one rests on

| Layer | What runs | Rests on |
| --- | --- | --- |
| Rules | `internal/messagingmaint/rules`: table tests for the retention floor and parsing, the cutoff, the four verdicts at their boundary seconds, the page budget | unit, no I/O |
| Family | `internal/messagingmaint`: admission, the handler, the receipt, retry and resume, two runners | real Postgres queue (`queuetest`), an in-memory store that implements the family's own port |
| Adapter | `internal/adapters/messagingstore`: scans, cursors, fenced deletes, the purge | Firestore emulator, using `docstore.Fenced` and `docstore.InTree` |
| Vector parity | `TestCleanupMatchesPythonOnEveryVector`: 28 scenarios, Python's recorded outcome against Go's end to end | Python on the emulator (recorded), then Go on the emulator and Postgres |
| Host | `cmd/maintd`: configuration, exit codes, all four passes, one job per tick, no migration | Postgres and the emulator, the real command function |

## Commands

From `backend-go/`, through the host heavy-command gate with no GCP credential in the environment:

```sh
# 1. Record Python (writes only `then` and `python_commit` in the vector file).
./scripts/with-firestore.sh ../backend/.venv/bin/python \
  internal/adapters/messagingstore/testdata/record_python.py \
  --backend ../backend --commit "$(git merge-base HEAD origin/main)"

# 2. Go, all layers.
./scripts/with-postgres.sh env TEST_FIRESTORE_REQUIRED=1 \
  ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 -v \
  ./internal/messagingmaint/... ./internal/adapters/messagingstore/... ./cmd/maintd/...

# 3. Static.
go build ./internal/messagingmaint/... ./internal/adapters/messagingstore/... ./cmd/maintd/...
go vet ./internal/messagingmaint/... ./internal/adapters/messagingstore/... ./cmd/maintd/...
make arch
go run github.com/golangci/golangci-lint/v2/cmd/golangci-lint@v2.15.0 run \
  ./internal/messagingmaint/... ./internal/adapters/messagingstore/... ./cmd/maintd/...
```

## Results

| Step | Result |
| --- | --- |
| Python recording | 28 vectors recorded in Slice 1 and replayed in Slice 2 |
| `go test -race -count=1` | Rules, queue, adapter and command tests with required Firestore and Postgres |
| Parity line | `PARITY unit=scheduled-jobs vectors=28 matched=23 unexplained=5 unrecorded=0 python=e9e08bd04a0830f85bf77a0f7e02686989cde551` |
| Lane lint | `0 issues.` |
| `make arch` | exit 0 |

"Matched" means: the paths of every document left in the database are equal, and the four per-pass counts are equal (or both runtimes refused to run: Python `ValueError`, Go a configuration error before any job exists).

## The vectors

`internal/adapters/messagingstore/testdata/cleanup_vectors.json`, format `messaging-cleanup-vectors/v1`. Each has a fixed clock, `given` documents (times relative to the clock or the cutoff), and `then`. Ids are synthetic (`uid-test-a`, `uid-test-b`).

Matched (23): `mm-01` empty store; `mm-02`, `mm-03` proof boundary (expiring exactly now is removed with its mirror, one second later is kept); `mm-04`, `mm-05` identity boundary and whole-subtree purge; `mm-06` linked, `mm-07` active, `mm-08` running row, `mm-09` no `last_inbound_at`: all kept; `mm-10`, `mm-11`, `mm-12` inbox boundary, done-only, and `inbox` collections outside `channel_identities`; `mm-13` waitlist boundary; `mm-14`, `mm-15` retention 7 against 30; `mm-16` an identity already marked; `mm-17` a mixed store; `mm-18` to `mm-21` the entry point (retention `6` and `thirty` refuse, unset is 30, `7` runs); `mm-22` an empty owner field counts as unlinked; `mm-d1-owner-whose-deletion-was-cancelled-is-cleaned`.

Unexplained (5): each is a departure the DESIGN note declares. `expect_go` is null in all five because only the captain sets it; the parity line counts them as unexplained until then. The test requires exactly these five departures, checks their Go counts and survivors, and fails if any matches Python.

| Vector | Departure | Python (recorded) | Go |
| --- | --- | --- | --- |
| `mm-d1-proof-owner-deleting` | MM-D1 | proofs 2; both owners' proof pairs deleted | proofs 1; the deleting owner's pair is left for the account wipe |
| `mm-d1-waitlist-owner-deleting` | MM-D1 | waitlist 2 | waitlist 1; the deleting owner's entry is left |
| `mm-d2-proof-without-uid` | MM-D2 | `KeyError`; nothing deleted in any pass | proofs 1, waitlist 1; the proof without `uid` is kept and counted |
| `mm-d4-kept-rows-at-the-head-of-the-order` | MM-D4 | identities 0 with limit 2: two kept rows fill the page | identities 1: the silent identity behind them is purged |
| `mm-d8-waitlist-entry-outside-a-user-document` | MM-D8 | waitlist 3 | waitlist 1; `channel_waitlist/...` at the root and under `teams/...` are kept |

MM-D3, MM-D5, MM-D6 and MM-D7 change nothing a single cleanup over a quiet store can show, so they have Go tests and no vector: `TestPurgeStopsWhenTheIdentityWasRecreated`, `TestAnInterruptedPurgeIsFinishedByTheNextCall`, `TestReceiptAddsUpAcrossARetryThatResumesAtTheFailedPass`, `TestTwoRunnersOneTickSweepOnce`, `TestTwoRunnersOneTickDeleteEachRowOnce`, `TestStoreFailuresMapToDeclaredCauses`.

### How Python is recorded

`record_python.py` gives each vector its own emulator project, seeds it, and calls the real `MessagingStore.cleanup(now=..., retention_days=..., limit=...)`, or for the entry vectors the real `utils.messaging.maintenance.run()` with only the store's clock fixed. It records the returned counts or the exception's class name, and every surviving document path. It refuses an emulator that is not on `127.0.0.1`, a credential variable, and a project name that is not `demo-*`.

One thing it has to do in a particular order: all vectors are seeded **before** the backend is imported. Importing the backend installs hooks on the Firestore classes (`backend/database/_client.py`) that write bookkeeping documents whenever a user document is set; seeded afterwards, those appeared as survivors in every vector with a user document (the first recording, discarded). The cleanup itself runs with the hooks installed, as in production, and adds no such document.

## Transaction and runner coverage

- `TestTwoRunnersOneTickSweepOnce` (family, Postgres): two admissions of one tick and two worker sets; one job row, one attempt, the store never entered by two callers at once.
- `TestTwoRunnersOneTickDeleteEachRowOnce` (adapter, Postgres and emulator): the same with real documents; 6 rows per pass, each pass reports 6 examined and 6 removed, one attempt.
- `TestMessagingCleanupSweepsItsTickOnceAndASecondRunAddsNothing` drives all four passes
  through `maintd`, checks the surviving documents and removal counts, and confirms a
  second run in the same hour leaves a newly expired row untouched.
- `TestPurgeAndInboundWriterSerializeOnTheIdentity` exercises both commit orders for
  the mark and an inbound timestamp update that checks the mark as Python does.
- `TestTwoPurgesOfTheSameTreeRemoveItOnce` races two adapter calls against the same tree.
- `TestPurgeRetryAfterAnUncommittedPage` commits a full page, cancels the next transaction
  after staging deletes, and checks Firestore rolls back that page. A fresh call removes the
  remainder, including a descendant below a missing parent. A repeat reports the root gone.
- `TestPurgeStopsWhenTheIdentityWasRecreated` lets a second purge finish, then recreates
  the root with a pending row before the first purge resumes.

## Mutation run (by hand)

2026-12-11T00:44Z, in a scratch copy of `backend-go/` outside the repository; the repository was not changed.

Mutation: `internal/messagingmaint/rules/rules.go:43`, `if days < Floor {` became `if false {` (the floor is dropped).

Same test command without `-race`. Result: exit 1.

```
ok    internal/messagingmaint
FAIL  internal/messagingmaint/rules
      TestRetentionRefusesAnythingBelowTheFloorOfSevenDays
      TestParseRetention
      TestCutoffIsWholeDaysBeforeNowAndNeverLessThanTheFloor
FAIL  internal/adapters/messagingstore
      TestCleanupMatchesPythonOnEveryVector
FAIL  cmd/maintd
      TestRetentionBelowTheFloorExitsBeforeAnyStoreIsOpened
      TestMessagingCleanupConfiguration
```

The floor is held at three layers: the rule, the vector that records Python refusing to run, and the host's exit before any store is opened. The run's filter kept only top-level test names, so which vector failed was not captured; `mm-18-retention-below-the-floor-refuses-to-run` is the one that exercises the floor. The family package passes under this mutation because its tests build a retention through the rule and never ask for one below 7; its own floor check on a stored receipt (`unit.go`, `Stored`) uses the constant, not the mutated line.

## What this oracle does not show

- **Shared parity harness.** Slice 2 uses the 28 store-level recordings. It has no
  `parity/corpus/scheduled-jobs/` or `cmd/parityd` mount for this unit.
- **Production.** Index availability (the four indexes in `DESIGN.md`), real row shapes and volume, and timing under the Cloud Run timeout are not measured. The emulator needs no index.
- **The emulator is not Firestore.** Ordering and cursor behaviour of the scans were tested only there.

## B5 regression coverage

The manifest sources match the recording at main revision `b02d9b1cba`.
The replay still reports 23 matches and the five departures listed above.

- `TestFirstPageRetryKeepsOriginalWindow` and `TestRetrySharesRemovalAndExaminationBudgets`
  exercise clock movement and partial failures on queue workers.
- `TestCorruptPassCountsCannotResetOrExpandBudget` rejects invalid checkpoint data.
- `TestStaleDeletesRespectCurrentOwnerExpiryAndInboxState` covers renewed, replaced,
  misaddressed and already deleted rows.
- `TestGroupCursorSurvivesDeletedAnchorAndTiedTimes` pages both collection groups.
- `TestPurgeKeepsDeliveryClaimedAfterMark` protects a late running delivery.
- `TestRetentionCannotWrapIntoTheFuture` and the command configuration table cover
  arithmetic overflow before store access.
