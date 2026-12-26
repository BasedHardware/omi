# Action-item store

The adapter behind the `action-items` API unit (`internal/api/actionitems`). It implements the
unit's `Reader`, `Conversations`, `Writer`, `PageCache` and `Shares` ports over Firestore
(`users/{uid}/action_items`), Redis and the queue. Draft: nothing mounts it in a serving binary.
Design and departures from Python: `docs/ports/actionitems/DESIGN.md`.

Every read is one `docstore.FencedRead` and every write one `docstore.Fenced` transaction, so
the owner's deletion marker is read inside the same transaction that reads or writes the rows.
A write is bracketed, in this order: effects job recorded (initializing) → writer ticket taken →
fenced transaction → ticket released → list version bumped if a document changed → job
activated. `commit` in `write.go` is the only place that order is written.

| Rule | Test (Firestore emulator, Redis, Postgres) |
| --- | --- |
| No write commits after the owner's deletion marker does; a writer already running is refused. | `TestNoWriteCommitsAfterTheDeletionMarkerDoes` |
| Create, batch update, delete and read for a deleting owner are refused and write nothing. | `TestAWriteForADeletingOwnerIsRefusedByTheStoreAndWritesNothing`, `TestEveryWriteRouteRefusesADeletingOwnerAndWritesNothing` |
| A hidden task is answered as one that does not exist, on the share routes and every single-task route; a reorder does not check. | `TestAHiddenTaskIsAnsweredAsOneThatDoesNotExist` |
| A shared task whose source conversation is deleted is left out of the preview and the accept, as one that no longer exists; a preview with none left is answered as an expired link, and a marker that cannot be read shows nothing. | `TestASharedTaskWithADeletedSourceIsAnsweredAsOneThatDoesNotExist`, `TestASharedLinkStaysGoneWhileADeleteRemovesItsTasks` |
| An update decides "exists, not deleted, not locked" inside its own transaction. | `TestAnUpdateRacingARetirementNeverWritesOntoTheRetiredItem`, `TestCompleteRacingDeleteLeavesNoDocumentAndNoError` |
| A batch is one transaction: every write or none; a missing id is never created. | `TestMutateAppliesABatchAtomicallyOrNotAtAll`, `TestBatchReorderIsAllOrNothingAndReportsWhatItDidNotChange` |
| A patch that changes nothing writes nothing. | `TestMutateDecidesAgainstTheStoredRowAndWritesOnlyWhatChanged` |
| Create stamps the account generation it read in its transaction. | `TestCreateStampsTheAccountGenerationItReadInItsOwnTransaction` |
| A create with an `Idempotency-Key` returns the first row; same title without a key is a second task. | `TestCreateWithAnIdempotencyKeyReturnsTheFirstRowAndWritesNoSecond`, `TestAKeyedCreateRetryAnswersWithTheFirstItemAndRecordsNoSecondJob` |
| A task citing a missing, deleted or recording conversation is refused and nothing is written. | `TestCreateRefusesATaskWhoseSourceConversationIsNotVisible`, `TestBatchCreateWritesEveryItemOrNone` |
| A delete screens and deletes a chunk atomically; over 499 ids are split into whole transactions. | `TestDeleteScreensAndDeletesAChunkInOneTransaction`, `TestDeleteSplitsALargeRequestIntoWholeTransactions`, `TestBatchDeleteRefusesALockedItemBeforeDeletingAnything` |
| Rows are returned as stored; an id that cannot name a document is absent; another tenant sees nothing. | `TestGetAndGetManyReturnRowsAsStoredAndTreatAnUnnameableIDAsAbsent`, `TestAReadOrWriteForAnotherTenantIsRefused` |
| The list ranks open before completed and dated before undated, finds rows with no `completed` field, drops soft-deleted rows. | `TestListRanksOpenBeforeCompletedAndDatedBeforeUndated`, `TestListReturnsNormalizedRows` |
| Conversation and date filters; scans page past 500 documents. | `TestListFiltersByConversationAndByDateRange`, `TestListReadsABucketLargerThanOneScanPage` |
| A list read stops at its document or time budget and says so. | `TestListStopsAtItsDocumentBudgetAndSaysSo` |
| The default list asks two counts whether a row with no `completed` field exists, scans for such rows only when one does, and spends the counts from the list budget. | `TestTheDefaultListScansForOldRowsOnlyWhenTheCountsSayOneExists` |
| When the open bucket accounts for every document in the snapshot, the list skips the completed query. | `TestDefaultListSkipsCompletedQueryWhenEveryDocumentIsOpen` |
| Ids, reminders-sync rows, conversation counts and the conversation gate. | `TestIDsReturnsTheCensusOrOneLiveBucket`, `TestPendingSyncSplitsRequestedFromExported`, `TestCountLeavesSoftDeletedRowsOutOfBothNumbers`, `TestConversationReportsVisibilityAndLock`, `TestConversationRoutesGateOnTheConversationThenReadAndCountItsItems` |
| Every write method bumps `ail:ver:{uid}` once when a document changed and closes its ticket whatever happened. | `TestEveryWriteMethodBumpsTheListVersionAndClosesItsTicket` |
| While any ticket is held the page-cache version reads `!busy`; the last release publishes a version for 7 days. | `TestTheCacheVersionReadsBusyWhileAWriterHoldsATicket` |
| A page computed before a write is not stored under the version that write created. | `TestAPageReadBeforeAWriteIsNotStoredUnderTheNewVersion`, `TestTheListAnswersFromItsCacheUntilAWrite` |
| Cache keys and entries are Python's, byte for byte. | `TestCacheKeysAndEntriesMatchThePythonRuntime` |
| The effects job exists, held back, before the write can commit, and is activated after. | `TestAWriteRecordsItsEffectsJobBeforeItCommitsAndActivatesItAfter` |
| A failed write leaves its job held back; a write that changed nothing removes the job it recorded. | `TestARefusedWriteLeavesItsJobHeldBackAndANoOpWriteRemovesIt` |
| A retry activates the first attempt's job; a later different write under the same key gets its own. | `TestARetryActivatesTheFirstAttemptsJobAndALaterDifferentWriteGetsItsOwn` |
| A keyed create keeps its original vector job, and an unchanged description can still refresh the index. | `TestAKeyedCreateKeepsOneVectorOperationAcrossRetries`, `TestAnUnchangedDescriptionStillQueuesAVectorRefresh` |
| A chunked delete records one job per transaction. | `TestAChunkedDeleteRecordsOneJobPerTransaction` |
| Share tokens round-trip in Python's Redis shape for 30 days; an accept is first only once; preview and acceptance read only granted tasks under the owner's deletion fence. | `TestShareTokensRoundTripAndAnAcceptIsFirstOnlyOnce`, `TestSharePreviewAndRecipientAcceptance` |

The unit's handlers are tested here too, against this store on the emulators, because an API
unit's tests may not import an adapter: `http_test.go` calls each route's handler directly.
`TestAnItemLivesThroughCreateReadUpdateCompleteAndDelete`,
`TestAnUpdateAnswersWithTheRowItsOwnTransactionLeft`, `TestSyncBatchWritesOnlyLiveUnlockedItems`,
`TestOnlyTheStaleWindowsBuildIsThrottledOrRefused`,
`TestLinksAreValidatedBeforeAWriteAndOnlyWhenATaskHasOne` and
`TestSearchAndIDsReadThroughTheStore` cover the routes the table above does not name.

## Not here yet

- The worker for `action_item_effects` and the conversation search hook implementation.

Run: `./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race ./internal/adapters/actionitemstore/...`

## Created-date paging

Python keeps the query order for equal sort keys. A descending creation date
therefore needs descending document IDs, including at a scan boundary.
`TestCreatedPagesMatchPython` compares IDs for adjacent offsets and counts
Firestore reads from the Go handler. The Python total includes admission.
Regenerate the compact cases from `backend-go` with

```sh
scripts/with-firestore.sh env PYTHONPATH=$PWD ../backend/.venv/bin/python internal/adapters/actionitemstore/paging/record.py
```

The one-document cases use Python's existing list budget override. The first
row beyond the allowance is charged and marks the page truncated. It cannot
take part in ranking or offset slicing.
