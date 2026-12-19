# Postgres session log

| Rule | Test |
| --- | --- |
| Concurrent retries share one chunk. Tenant scopes cannot read or write each other's chunks. | `TestAdmitIdempotentAndOwnerScoped` |
| VAD silence records a receipt without a session or work for compute. | `TestSilentIntakeRecordsWithoutCreatingSession` |
| One SQL grant authorizes paid compute. Settlement accounts for a chunk once. | `TestPackedClaimAndOnePaidGrantAfterLostResponse` |
| With backfill slots, a foreground or fresh native claim can pull earlier eligible parts of its own recording. Unrelated late work waits for an aged turn. | `TestNativeClaimOnlyPullsEligiblePredecessors` and `TestSplitNativeRecording` in workerd |
| With backfill slots, one claim in four per route (`agedTurnEvery`) seeds from a class below fresh foreground work: foreground non-fresh, then late fresh, then late non-fresh, in rotation. A steady stream in one class cannot starve the others on GPU or vendor routes. An empty aged turn falls back to the fresh-first order. Each aged seed fixes both priority keys and walks the same index. | `TestAgedTurnClaimsEveryLowerClassUnderFreshArrivals`, `TestSessionPollPlans/aged*`, `TestClaimPlan` |
| A lost grant without a receipt goes back to pending: a GPU chunk with the failure backoff while it has attempts left and then to the vendors, a vendor chunk once, to the other vendor. The last one settles as failed, once, with `failure_reason` in its metadata. | `TestExpireAuthorizedSettlesPaidFailureOnce`, `TestLostGPUWorkerRetriesWithBackoffThenGoesToAVendor` and `TestLostVendorCallsStillSendAtMostTwice` in workerd |
| A chunk gets at most two vendor sends in its life, counted on its row. `owner_usage` meters a chunk once, when it completes, never for a failed or repeated send. A paid Soniox job cut off by shutdown is saved on the row and resumed, not bought again. A chunk waits out an allowance hold before its second send. A deleted or refused chunk is never sent again. | `TestFailedVendorSendGetsOneMoreFromTheOther`, `TestDeletedOrRefusedAudioIsNeverResent`, `TestShutdownRecordsACallItCutsOff`, `TestAllowanceHoldStopsTheSecondSend` in workerd |
| A refused owner cannot admit or compute, and previously issued reservations are revoked. | `TestDeletionGraceStopsAdmissionAndComputeAndRevokesReservations` and `TestWorkerPurgesRefusedStaging` in workerd |
| Admission requests with the same chunk manifest append to one receipt. | `TestSessionAdmissionAppendsToOneHandleAcrossRequests` in workerd |
| An upload poll reads its tenant's chunk states and original file count. | `TestSilentUploadStatusIsTerminalAndTenantScoped` |
| An upload poll (`Status`, `Finished`) reads only its upload's chunks through `session_upload_lookup`, never every chunk of the owner, and every tenant-scoped read probes `queue_tenants` by key: its `uid` has the database collation, `session_chunks.uid` has `"C"`, so it is compared with the parameter or an explicit `COLLATE "default"`. | `TestUploadStatusPlans` |
| Out-of-order completions publish in capture order. Idle summary runs once. A deleted conversation stays absent. A parked free-plan chunk opens no placeholder until released. | `TestSessionPublicationAndSummaryOnPostgresAndFirestore` in workerd |
| Kinds never share a session: capture-gap binding joins only the chunk's kind, a conversation target belongs to one kind, and a chunk key cannot be replayed as another kind. Record kinds carry sealed ranges that hold every chunk; only a native recording carries a Finish. | `TestRecordKindsKeepTheirOwnSessionsAndEvidence` |
| A later Finish revision or reseal replaces the Finish and reopens its promotion; an older offer is kept out; a same-revision conflict is refused. A promotion is recorded once. | `TestNativeFinishIsOrderedAndPromotionIsRecordedOnce` |
| A finished, drained recording publishes without the debounce and summarizes once its promotion is recorded. | `TestFinishedRecordingPublishesAndSummarizesWithoutIdle` |
| `ReleasePaid` reads the plan itself and releases only a paid owner's held chunks, through `ProcessHeld`'s statement, oldest first at `PaidReleaseRate` seconds of audio per second. An unpaid owner gets `unpaid` with no receipt. A repeated key releases nothing; a new key finds `none`. `ProcessHeld` (rate 0) still releases everything at once. A dry run runs the same statement and rolls it back, writing no row or receipt. | `TestReleasePaidPacesOnlyAPaidOwnerOnce`, `TestLifecycleOnDemandAudio` |
| A BYOK-funded chunk (metadata `funding: byok`) is not held by platform entitlement and is not metered in `owner_usage`; a platform chunk in the same session keeps both. | `TestBYOKChunksBypassEntitlementHoldAndMetering` |
| BYOK vendor settlements and expired BYOK grants keep their paid mark but add no owner usage. | `TestBYOKVendorAndExpiredGrantsAreNotMetered` |
| Only a committed backfill manifest has a receipt. A sealed epoch preserves it and a second owner cannot read it. | `TestBackfillReceiptSurvivesReplayAndSeal` |
| Journal leases expire independently of account policy. Generation zero is fenced and adjacent ordinary speech remains in its own session. | `TestJournalClaimAndGrantRecheckGenerationZero` |
| Only the original journal work owns projected speech. Pending results withhold usage and failed or reused chunks contribute zero. | `TestJournalUsageOnlyChargesInsertingWorkAfterProjection` |
| A Soniox staging path waits out the vendor lease, then goes to one sweeper per 15 minutes until its DELETE is confirmed. Rows hold no owner, so erasure keeps the duty. | `TestSonioxStagingWaitsForItsPassThenRetriesUntilForgotten`, `TestSonioxStagingOutlivesTheVendorPass` in workerd |
| `PromoteFinished` promotes only a finished recording whose latest revision is published with every chunk settled, and only under its current Finish. | `TestNativeRecordPublishesWithoutDebounceAndPromotesOnce`, `TestNativeFinishOrderingReopensPromotionOnlyForNewerFinish` in workerd |
| Tombstoning a deleted session settles its unclaimable pending chunks and expired unauthorized reservations, `Release` settles chunks of already-deleted sessions directly to `failed`, and `SealEpoch` settles any pre-existing orphaned deleted-session chunks while still waiting on active/authorized leases and unfinished privacy purges. | `TestSealEpochSettlesOrphanedDeletedSessionChunks` |

## Summary readback

1. Release applies `015_summary_cohort.sql` only through `migrate-only:<rendered_sha256>`.
   Check the ledger and six nullable columns before install. Stop on a 5s lock timeout
   or increased sessions write latency. The [measurement switch](../../../../backend/docs/listen_pusher_pipeline/observability.md#go-batch-first-summary-cohorts)
   needs the Python receiver of the outbox marker and both workerd replicas serving.
2. Choose a UTC start S after enablement. Independently pin the actual ramp revision,
   workerd image, sync and integration revisions through cutoff. In an existing read-only
   prod-jobs connection, run [summary_cohort.sql](summary_cohort.sql) once with S bound
   as a timestamptz after S + 18 minutes. For psql, prefix the file with
   `PREPARE cohort(timestamptz) AS` and follow it with `EXECUTE cohort('<S in UTC>');`.
   Use a fresh read-only transaction with a bounded statement timeout. No new grants.
   The observation cutoff is the query's statement time. Save the aggregates then,
   since a later snapshot cannot reconstruct prior pending status or counters.
3. For external_upload, check the original revision against the monitored image.
   Each row for [S, S + 15 minutes) must satisfy
   `on_time + late + pending + terminal + unobserved = eligible`. Exactly 180s is
   on time. A live SQL obligation awaiting dispatch or a committed retry is pending.
   Parked or deleted without delivery is terminal. Accepted without a delivery
   receipt stays unobserved. A null revision reports unstamped candidates separately.
   Hold on any missing coverage, empty result, unmatched observation, mixed revision,
   erasure gap, cohort leakage or failed reconciliation. Retain all groups.
4. Compare committed attempts, committed retry markers and delivery p50/p90 separately.
   Also report GMP increases over matched windows for `omi_go_batch_session_steps_total`
   (summarize), `omi_batch_rollout_session_settlements_total` (Go) and
   `omi_go_summary_callback_total`. A rolled-back dispatch may still appear in GMP.
   None of these event-time totals supplies the cohort denominator.

Keep Python's outbox consumer until replacement execution is durable and idempotent,
custody and cost checks pass, pending retries drain and matched settlements and
latency qualify. See `TestSummaryCohortReadback`, `TestSummaryCohortFinishReplacement`
and `TestSummaryCohortSurvivesReopenAndRestart`.
