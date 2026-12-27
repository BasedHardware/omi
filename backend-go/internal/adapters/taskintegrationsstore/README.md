# Slice 1 task integration adapter

All reads and writes use the account deletion fence. Generation and data are checked in the same Firestore transaction. Peer lookups take the caller's transaction and Candidate effects run after feedback and its override commit.

| Contract | Verification |
| --- | --- |
| Firestore projects only `connected` and the chosen destination ids, including on continuation pages | `TestConnectionQueryRequestsOnlyStatusAndDestinationAcrossPages` |
| Status projects the stored `connected`. Python also stores false there when it withdraws a connection whose tokens do not match its `credential_marks` (`_own_connection`), so no token is needed here. The selected default is read independently | `TestStatusReturnsOnlyConnectionStateAndIndependentDefault` |
| Debug visibility accepts the legacy bare hash and drops malformed audit rows | `TestDebugScopeExpiryAndMalformedRecords` |
| Concurrent intervention writes replay one receipt | `TestInterventionReceiptReplaysAcrossConcurrentRequests` |
| The data fence refuses a receipt even when the HTTP gate is bypassed in the test | `TestStoreFenceRefusesReceiptForDeletedOwner` |
| Feedback commits its override before the Candidate effect and retries the effect on replay | `TestFeedbackReplaysCandidateEffectAfterCommit` |
| Outcomes authorize Candidate, task, workstream and artifact links | `TestOutcomeFollowsCandidateTaskWorkstreamAndArtifact` |
| Snapshots bind to the header device, reject older input and prune expired receipts | `TestSnapshotsStoreBoundDeviceAndRejectOldState` |
| Redis state encodes the owner as Python does | `TestStateOwnerMatchesPythonJSON` |
