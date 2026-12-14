# Postgres session log

| Rule | Test |
| --- | --- |
| Concurrent retries share one chunk. Tenant scopes cannot read or write each other's chunks. | `TestAdmitIdempotentAndOwnerScoped` |
| VAD silence records a receipt without a session or work for compute. | `TestSilentIntakeRecordsWithoutCreatingSession` |
| One SQL grant authorizes paid compute. Expiry cannot grant again. Settlement accounts for a chunk once. | `TestPackedClaimAndOnePaidGrantAfterLostResponse` |
| An expired paid reservation without a receipt reaches terminal failure and counts as one paid call. | `TestExpireAuthorizedSettlesPaidFailureOnce` |
| A refused owner cannot admit or compute, and previously issued reservations are revoked. | `TestDeletionGraceStopsAdmissionAndComputeAndRevokesReservations` and `TestWorkerPurgesRefusedStaging` in workerd |
| Admission requests with the same chunk manifest append to one receipt. | `TestSessionAdmissionAppendsToOneHandleAcrossRequests` in workerd |
| An upload poll reads its tenant's chunk states and original file count. | `TestSilentUploadStatusIsTerminalAndTenantScoped` |
| Out-of-order completions publish in capture order. Idle summary runs once. A deleted conversation stays absent. | `TestSessionPublicationAndSummaryOnPostgresAndFirestore` in workerd |
| Kinds never share a session: capture-gap binding joins only the chunk's kind, a conversation target belongs to one kind, and a chunk key cannot be replayed as another kind. Record kinds carry sealed ranges that hold every chunk; only a native recording carries a Finish. | `TestRecordKindsKeepTheirOwnSessionsAndEvidence` |
| A later Finish revision or reseal replaces the Finish and reopens its promotion; an older offer is kept out; a same-revision conflict is refused. A promotion is recorded once. | `TestNativeFinishIsOrderedAndPromotionIsRecordedOnce` |
| A finished, drained recording publishes without the debounce and summarizes once its promotion is recorded. | `TestFinishedRecordingPublishesAndSummarizesWithoutIdle` |
| A BYOK-funded chunk (metadata `funding: byok`) is not held by platform entitlement and is not metered in `owner_usage`; a platform chunk in the same session keeps both. | `TestBYOKChunksBypassEntitlementHoldAndMetering` |
| BYOK vendor settlements and expired BYOK grants keep their paid mark but add no owner usage. | `TestBYOKVendorAndExpiredGrantsAreNotMetered` |
| A Soniox staging path waits out the vendor lease, then goes to one sweeper per 15 minutes until its DELETE is confirmed. Rows hold no owner, so erasure keeps the duty. | `TestSonioxStagingWaitsForItsPassThenRetriesUntilForgotten`, `TestSonioxStagingOutlivesTheVendorPass` in workerd |
| `PromoteFinished` promotes only a finished recording whose latest revision is published with every chunk settled, and only under its current Finish. | `TestNativeRecordPublishesWithoutDebounceAndPromotesOnce`, `TestNativeFinishOrderingReopensPromotionOnlyForNewerFinish` in workerd |
