# batchunit/shadow: Go batch decisions beside Python, for comparison only

The shadow watches a small internal cohort's batch units. It reads Python's batch state through
`PythonState`, runs Go's batch decisions through `batchunit.Service` with shadow adapters, and
records both sides in its own Postgres database through `Sink`, for comparison.

Guarantees the slice must keep, each enforced by a test in `cmd/batchshadowd` or the adapters:

- It reads Python's state and never writes it: `PythonState` has no write method, and the
  Firestore reader it is built on has none either.
- It makes no paid call. The binary has no vendor key, bucket or encryption secret, and the
  speech port returns a digest of Python's already-paid result, never transcript text.
- It writes nothing a user can see. Its only store is the `batch_shadow` database.
- It holds no transcript text or result URI. Rows expire, and erasing an owner removes them.

## Ports

| Port | Implemented by |
| --- | --- |
| `PythonState` | `internal/adapters/pythonbatch` |
| `Sink` | `internal/adapters/shadowsink` |
| `Units` | `batchunit.Service` |

## Rules and the test for each

| Rule | Test |
| --- | --- |
| Admission uses the ledger segment identity, Python capture time rounded to a microsecond, and the frozen route | `TestPlanUsesLedgerIdentityCaptureAndFrozenRoute` |
| Missing segments and missing or malformed job facts produce incomplete inputs | `TestPlanReportsMissingSegmentIDs`, `TestPlanNeverDefaultsMissingOrInvalidInputs` |
| Transient sink failure leaves the cursor in place, and retries reuse the queue job | `TestIngestKeepsCursorUntilAdmissionIsRecorded` |
| The ten-minute cursor overlap and daily 48-hour rescan pick up late commits. Idle polls share one deletion check per owner and advance past settled ledger rows | `TestIngestReplaysAndFindsLateRowsWithinCursorOverlap`, `TestIngestDailyRescanRepairsOutOfOverlapRows`, `TestPollSharesDeletionCheckAndKeepsLedgerCursors` |
| A walk pages by creation time and content key, so any number of rows can share a timestamp. The stored cursor moves to a timestamp only after every row at it is recorded | `TestFullPagesOfOneTimestampAdvanceWithoutSkippingOrRepeating`, `TestIngestPagesAcrossTiedLedgerTimestamps`, `TestIngestRetriesTheWholeTimestampGroupAfterFailure`, `TestObserveRetriesTheWholeTimestampGroupAfterFailure` |
| An incomplete segment or a job with a different owner never enters the queue | `TestIngestRecordsIncompleteAndRefusesForeignJobs` |
| Observation walks at most 200 links across the cohort per pass, resumes unfinished walks, and refreshes the charge | `TestObserveResumesChainAtTwoHundredAndRefreshesUsage`, `TestObserveSharesItsLimitAcrossOwnersAndCompletesFullWalks` |
| Each pass reserves its Firestore reads before issuing them | `TestBothPassesStopBeforeSpendingUnavailableReads` |
| Deletion and cohort removal erase the owner and close queue admission. Result and job observations require a fresh, budgeted deletion check after the reads | `TestDeletingAndRemovedOwnersAreErased`, `TestObserveRechecksDeletionAfterReadingJobs` |
| P1 terminal coverage | `TestTerminalCoverage` |
| P2 terminal disposition | `TestTerminalDisposition` |
| P3 charged speech within one millisecond | `TestChargedSpeech` |
| P4 paid operation count and frozen route | `TestPaidCalls` |
| P5 visible conversation placement and order | `TestVisibleOrdering` |
| P6 deletion parity | `TestDeletion` |
| DR-1 repair loops require per-loop replacement proof | `TestRepairLoopsNeedProofForEachNamedLoop` |
| DR-2 unit boundaries may differ when upload words, placement, order and charged seconds agree | `TestServerSideUnitSizingKeepsUploadEvidenceStrict` |
| DR-3 dropping silence requires explicit proof and zero charged seconds | `TestSilenceOmissionNeedsProofAndZeroCharge` |
| DR-4 internal Go fields require rollback-read proof | `TestGoOwnedFieldsRequireRollbackProof` |
| DR-5 commit order metadata may differ with identical visible placement and order | `TestCommitSequenceKeepsVisibleEffectsStrict` |
| DR-6 retry timing may differ given the same paid operations and disposition | `TestRetryTimingKeepsCallsAndDispositionStrict` |
