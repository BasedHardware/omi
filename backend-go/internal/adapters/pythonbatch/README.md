# pythonbatch

The Go batch shadow observes Python through explicit document lookups and one
owner-scoped ledger query. It requires a queue capability for each call and uses
the same tenant for both the capability and the data returned. The adapter has
no Firestore writer, audio reader, recognizer, or decryption dependency.

The binary meters actual Firestore calls with `docstore.WithReadCounter` and
prefixes each operation with `batchshadowd:`. With a different `Reads`
implementation, `Source.CountCall` meters each attempted call using
`batchshadowd:lookup`, `batchshadowd:scan_children`, or
`batchshadowd:read_deletion_marker`. Wire one hook per reader. Register
`Causes()` with `batchunit.Declaration`.

## Shadow port semantics

- `ResultSpeech` carries a digest in `Transcript.Text`. The digest comes from the
  existing Python job's result reference and outcome. Python indexes that result
  by segment, so recovery can observe the same segment again but cannot prove a
  commit by Go operation ID alone. Pending work yields using the recorded Python
  enqueue age, since Go refunds yielded attempts. Recovery without a result
  matches `ErrNotCommitted`; `Service.Exhausted` parks with the original cause.
- `Accounts` checks only the deletion marker. The zero funding snapshot opts the
  shadow out of billing decisions and conveys no entitlement generation or BYOK
  evidence. The slice holds on any marker. This is stricter than Python's
  access rule for cancelled or billing-failed markers.
- Missing held speech and ledger usage are nil. Nullable identifiers and fields
  represented by scalars in the shadow port use their Go zero value when absent.
  Lookups reject a malformed numeric job or result field. Vendor attempts count recorded entries. Legacy provider intent cannot establish
  the full attempt history. A job route is read from the explicit route or the
  serialized frozen policy. A job with neither provides no route.
- Production uses `users/{owner}/sync_content_ledger`; dev uses the Python stage
  suffix `sync_content_ledger_dev`. The ledger content key is the document ID
  within the owner's ledger.

## Rules and tests

| Rule | Test |
| --- | --- |
| Ledger scans apply the time bound and limit within one owner and preserve absent usage separately from zero | `TestEmulatorLedgerScansOnlyTheScopedOwner` |
| Dev reads the stage-qualified ledger; returned foreign or nested paths are rejected | `TestEmulatorDevLedgerUsesPythonStageSuffix`, `TestLedgerRejectsForeignAndNestedRows` |
| Job lookup preserves order, rejects foreign jobs, checks capabilities and bounds, and copies only observed metadata | `TestJobViewPreservesOptionalFieldsAndFrozenRoute`, `TestReadsRejectForeignDocumentsAndInvalidCapabilities`, `TestEmulatorJobMappingRetainsTimingAndMeasuredZero` |
| Malformed job and result evidence is rejected before it can be counted as zero | `TestReadsRejectMalformedNumericEvidence` |
| Results after the first must name a predecessor; a nonempty owner log needs both a tail and a positive sequence | `TestEmulatorReadsCommitChainAndOwnerTail`, `TestEmulatorRejectsBrokenCommitLinks`, `TestEmulatorRejectsBrokenOwnerTail` |
| Speech returns a digest for ready or committed jobs, yields while pending, fails held or absent jobs, and rejects unreadable evidence | `TestSpeechMapsPythonStatesToQueueOutcomes`, `TestSpeechDoesNotDefaultMissingResultOutcome`, `TestEmulatorSpeechMapsPythonStates` |
| Pending backoff grows to ten minutes without process-local state | `TestPendingBackoffDoublesAndCapsUsingStoredEnqueueTime` |
| A deletion marker blocks admission, work and reconciliation; an absent marker produces the shadow funding snapshot | `TestAccountsAndRecoveryFailClosedOnDeletion`, `TestAccountsWithoutMarkerReturnsUnversionedFunding`, `TestEmulatorDeletionMarkerHoldsAdmissionAndWorker` |
| Every attempted read is counted even when it fails or returns nothing | `TestEveryReadAttemptIsMeteredIncludingFailuresAndEmptyResults` |
