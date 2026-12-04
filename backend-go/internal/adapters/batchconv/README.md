# Batch conversation projection

`Store` implements the P-SHELL point-read and write-group ports. Prefer
`AssignPart` for serving: it reads the receipt, discovers candidates, gives
the pure rule its requested snapshots and commits the result in a single
fenced attempt. The split ports validate detached snapshots by revision and
necessarily read those witnesses again. They are useful for replay tooling
whose plan and execution are intentionally separate. Wire the store into
`ProjectWorker.AtomicAssign` to use the fused path.

| Rule | Python source | Check |
| --- | --- | --- |
| Account marker, privacy generation, global restore fence, pin, upload binding and source/target tombstones authorize the transaction | `backend/database/batch_pipeline_privacy.py:736–932`, K8 ledger authority | `TestErasureAndTombstonesRefuseEntireGroup` |
| A part receipt and every conversation/index write share one commit. An exact replay has zero writes and a changed digest conflicts | `backend/database/conversations.py:5936–5986`, `backend/database/batch_pipeline_projection_session.py:552–655` | `TestReplayLeavesUpdateTimesUnchanged`, `TestPythonAssignmentRowsMatchOnEmulator` |
| Canonical, rollover, donor, ancestor and per-owner day/recent index mutations match the stored rows | `backend/utils/sync/assignment.py:1508–1537`, `backend/utils/sync/assignment_index.py:26–61` | `TestPythonAssignmentRowsMatchOnEmulator` |
| Transcript, manual-speaker and derived fields use the storage protection policy. A deletion removes the field while explicit null and unrelated nested values survive | `backend/database/sync_assignment.py:48–104`, `backend/database/conversations.py:250–266,428–565,4631–4642` | `TestPythonAssignmentRowsMatchOnEmulator`, `TestFieldDeletesPreserveSiblingKeysAndNull` |
| Point reads include missing documents. An attempt reads each distinct point once, including authority reads shared with assignment | `backend/utils/sync/assignment.py:291–314`, `backend/utils/sync/assignment_index.py:26–42`, `backend/database/capture_coverage.py:79–84,177–198` | `TestAssignmentAttemptMetersDistinctPointReads`, `TestStalePointWitnessRollsBackWholeGroup` |
| Temporal query hints are owner-scoped. Direct targets skip discovery | `backend/database/conversations.py:6035–6102`, `backend/database/sync_live_overlap.py:14–72`, `backend/utils/sync/live_overlap.py:143–170` | `TestDiscoveryRefusesUnscopedFallback` covers the current fail-closed path |

The fixture generator uses P-ASSIGN's Python goldens and Python's real
assignment and storage encoder for the additional donor, ancestor and rollover
cases. The emulator comparison checks every resulting field. It compares
protected content after authentication and decoding, and checks the shape of
opaque Home revision tokens. Fresh ciphertext, compression bitstreams and
random revision tokens can differ while preserving the stored value.

Correction-anchor verification reads and authenticates the existing overlay
inside the part transaction (`TestCorrectedSpeechCannotMoveWithinPart`).

## Platform seams

- `(*docstore.Tx).ScanChildren(parent docstore.Ref, scan docstore.GroupScan) ([]docstore.ScanRow, error)`
  is required for unbound discovery. It must run the metadata projection in the
  current transaction, preserve Firestore's implicit sort-key tiebreak, and
  allow `Limit: 0` for the uncapped legacy closest query. Until then the adapter
  returns `ErrDiscovery` for unbound lookups.
- PA-11 point reads work with today's fenced `Tx.GetVersion`, one request per
  distinct document per attempt. A multi-document `GetAllVersions` would combine
  RPCs without changing billed-document counts.
- A deletion-aware masked update would let the adapter write dotted field changes
  without reconstructing the row. Until then the fallback applies each change to
  the transaction snapshot and stores the result, under the same transaction
  conflict check. Member mutations must already represent the final edit per row.

The serving composition must supply normalized speech bounds and capture
partition facts for discovery. The
codec handles inline storage. Offloaded transcript pointers are refused until the
projection adapter has a guarded pointer reader. The first-week paid-start lookup
and the complete shared-coverage eligibility
rules need their corresponding projection inputs before those cases are qualified.

| Worker result rule | Check |
| --- | --- |
| The Python word and VAD payload builds receipted P-ASSIGN transcript writes. | `TestWorkerSpeechBuildsAssignmentWrites` |
