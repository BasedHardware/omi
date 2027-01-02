# Postgres session log

| Rule | Test |
| --- | --- |
| A covered replacement starts with a new reservation after the missing copy was refunded. Funded replacements charge no monthly seconds. | `TestCoveredReplacementUsesOnlyItsNewReservation` |
| Concurrent retries share one chunk. Tenant scopes cannot read or write each other's chunks. | `TestAdmitIdempotentAndOwnerScoped` |
| VAD silence records a receipt without a session or work for compute. | `TestSilentIntakeRecordsWithoutCreatingSession` |
| A silent GPU handover returns unused seconds to held recordings in the charged month. | `TestSilentGPUHandoverReleasesHeldAudio` |
| A compute grant that waits past lease expiry leaves the chunk available for another worker. | `TestComputeLeaseExpiresWhileWaitingForRow` |
| One SQL grant authorizes paid compute. Settlement accounts for a chunk once. | `TestPackedClaimAndOnePaidGrantAfterLostResponse` |
| With backfill slots, a foreground or fresh native claim can pull earlier eligible parts of its own recording. Unrelated late work waits for an aged turn. | `TestNativeClaimOnlyPullsEligiblePredecessors` and `TestSplitNativeRecording` in workerd |
| With backfill slots, one claim in four per route (`agedTurnEvery`) seeds from a class below fresh foreground work: foreground non-fresh, then late fresh, then late non-fresh, in rotation. A steady stream in one class cannot starve the others on GPU or vendor routes. An empty aged turn falls back to the fresh-first order. Each aged seed fixes both priority keys and walks the same index. | `TestAgedTurnClaimsEveryLowerClassUnderFreshArrivals`, `TestSessionPollPlans/aged*`, `TestClaimPlan` |
| A lost grant without a receipt goes back to pending: a GPU chunk with the failure backoff while it has attempts left and then to the vendors, a vendor chunk once, to the other vendor. The last one settles as failed, once, with `failure_reason` in its metadata. | `TestExpireAuthorizedSettlesPaidFailureOnce`, `TestLostGPUWorkerRetriesWithBackoffThenGoesToAVendor` and `TestLostVendorCallsStillSendAtMostTwice` in workerd |
| A chunk gets at most two ordinary vendor sends, counted on its row. `owner_usage` meters a chunk once, when it completes, never for a failed or repeated send. A paid Soniox job cut off by shutdown is saved on the row and resumed, not bought again. A chunk waits out an allowance hold before its second send. A deleted or refused chunk is never sent again. | `TestFailedVendorSendGetsOneMoreFromTheOther`, `TestDeletedOrRefusedAudioIsNeverResent`, `TestShutdownRecordsACallItCutsOff`, `TestAllowanceHoldStopsTheSecondSend` in workerd |
| A `cohere` chunk is claimed only by a Cohere worker. Whatever does not end in a transcript there becomes an ordinary first send at its vendor: a failure, a grant given back or lost, an empty answer, 5 minutes without a grant, or the lane switched off. | `TestCohereAndParakeetWorkersNeverShareAClaim`, `TestCohereFailureGoesToTheChosenVendor`, `TestCohereSweepLeavesNoChunkBehind`, `TestCohereCompletion` in workerd |
| Two transient vendor failures settle a piece immediately. Only a new pair of errors schedules one final send 24 hours later. The leader reopens at most ten hours per rolling day. Final words can join a visible conversation without reopening its notes. | `TestSecondErrorEligibility`, `TestSecondErrorFinalOutcomes`, `TestSecondErrorRollingBudget`, `TestSecondErrorLiveFences`, `TestSecondErrorOffAndLegacy`, `TestSecondErrorWordsLeaveFinishedNotesAlone` in workerd |
| A refused owner cannot admit or compute, and previously issued reservations are revoked. | `TestDeletionGraceStopsAdmissionAndComputeAndRevokesReservations` and `TestWorkerPurgesRefusedStaging` in workerd |
| Admission requests with the same chunk manifest append to one receipt. | `TestSessionAdmissionAppendsToOneHandleAcrossRequests` in workerd |
| An upload may name held chunks as covered (SCA-10803): the edge proved its samples identical to them and sends no audio for them. The receipt follows those chunks. Only an already transcribed (`complete`) ordinary upload of the same epoch, not reopened by a phone retry, in a session `visibleSession` admits, can be covered; audio still being transcribed is sent whole. Otherwise, or when workerd already has one of the upload's own pieces, the whole admission is refused with `covered_changed` and the edge sends the audio again. `RepeatCandidates` offers only the same owner, device, source, lock and privacy generation, with a trusted clock. A retry whose receipt exists gets `RepeatReceipt`, that receipt's own pieces in any state, so it is cut the same way without stored audio and its failed audio can be transcribed again. | `TestRebundledFileIsNotTranscribedTwice`, `TestRepeatOfAudioStillBeingTranscribedIsSentWhole`, `TestOnlyTranscribedAudioIsCovered`, `TestHiddenSessionsAreNeverCovered`, `TestRepeatChainCoversEachHeldPiece`, `TestRepeatCandidatesKeepTheirScope`, `TestRepeatOfDeletedRecordingIsRefused`, `TestRepeatCannotCoverUncommittedAudio`, `TestRepeatRetryKeepsItsReceipt`, `TestRetryOfAFailedUploadIsCutByItsOwnReceipt`, `TestReceiptBeforeCommitAndAfterAPurge`, `TestTrimmedUploadIsRefusedWhenItsNewPieceIsAlreadyKnown`, `TestSessionRepeatAdmitsAnUploadOfOnlyHeldAudio` in workerd |
| An upload poll reads its tenant's chunk states and original file count. | `TestSilentUploadStatusIsTerminalAndTenantScoped` |
| An upload poll (`Status`, `Finished`) reads only its upload's chunks through `session_upload_lookup` (GIN fastupdate off to avoid scanning a pending list), never every chunk of the owner, and every tenant-scoped read probes `queue_tenants` by key: its `uid` has the database collation, `session_chunks.uid` has `"C"`, so it is compared with the parameter or an explicit `COLLATE "default"`. | `TestUploadStatusPlans`, `TestUploadLookupFastUpdateOff` |
| `Finished` probes each waiting tenant once, groups up to 64 distinct handles per GIN scan, then joins on the exact owner and handle and collapses equal states before probing sessions. JIT stays off only for this transaction. Only the subsequent scoped `Status` read returns counts and conversation IDs. | `TestUploadStatusPlans`, `TestFinishedSharedChunks`, `TestFinishedTransaction` |
| Out-of-order completions publish in capture order. Idle summary runs once for the words it covers. A deleted conversation stays absent. A parked free-plan chunk opens no placeholder until released. | `TestSessionPublicationAndSummaryOnPostgresAndFirestore` in workerd |
| Words that reach an uploaded conversation after its notes were requested reopen the request in the flush that stores them, 10 quiet minutes later and at least 30 minutes after the last such request. Silence, failures, refused words and repeated settlements reopen nothing. The fifth late request is the last: later words stay in the transcript only, and `summary_disposition='late_capped'` marks the session. `summary_attempts` counts the late requests that the outbox took, not refused ones or words that join a run which waits for the daily limit. A reopened session holds an epoch seal only until its request. | `TestLateWordsAskForNotesOnceAfterTheQuietPeriod`, `TestOnlyNewWordsReopenNotes`, `TestLateNotesAreSpacedAndLimitedPerConversation`, `TestWordsThatMakeNoLateRequestAreNotCounted`, `TestReopenedNotesDoNotCrowdOutNewSessions` in sessionprivacy, `TestLateWordsReachTheNotes` in workerd |
| Kinds never share a session: capture-gap binding joins only the chunk's kind, a conversation target belongs to one kind, and a chunk key cannot be replayed as another kind. Record kinds carry sealed ranges that hold every chunk; only a native recording carries a Finish. | `TestRecordKindsKeepTheirOwnSessionsAndEvidence` |
| A malformed Finish stays unpromoted while the worker promotes a healthy recording on the same page. | `TestPromotionPassesUnreadableFinishes` |
| A later Finish revision or reseal replaces the Finish and reopens its promotion; an older offer is kept out; a same-revision conflict is refused. A promotion is recorded once. | `TestNativeFinishIsOrderedAndPromotionIsRecordedOnce` |
| A finished, drained recording publishes without the debounce and summarizes once its promotion is recorded. | `TestFinishedRecordingPublishesAndSummarizesWithoutIdle` |
| Seconds left in a month go to the oldest held chunks, after an upload that brought a decision and after a settlement, in the month that either was charged to. A chunk whose audio a conversation already has is set aside and never charged. | `TestAnUploadDoesNotChargeHeldAudioThatAConversationHas`, `TestASettlementDoesNotChargeHeldAudioThatAConversationHas`, `TestHeldAudioStaysHeldWhileItsRecordingsCannotBeRead`, `TestALongRepeatDoesNotKeepOtherHeldAudioWaiting`, `TestAnExpiredHoldDoesNotKeepOtherHeldAudioWaiting`, `TestHeldAudioIsReleasedInTheMonthOfTheDecision` |
| Every five minutes workerd checks up to ten owners whose phone files have awaited a `speech_due` decision for at least two hours, even if they stop recording. | `TestOverdueSpeech`, `TestOverdueSpeechPassesBlockedOwners`, `TestOverdueSpeechConcurrent`, `TestOverdueSpeechContinuesAfterOwnerError` |
| That pass reads up to 5,000 conversations for an owner whose empty rows fill the normal 800, at most once an hour per replica. An incomplete search never proves a non-match. | `TestOverdueSpeechReadsPastLeftovers`, `TestOverdueSpeechReadsACrowdedOwnerOnceAnHour` |
| A phone file isn't counted while a recording from the same device that received sound over the same time can still get words. An open archive can reach an hour past its stored sound. Unresolved uploads and ambiguous legacy recordings can keep a file waiting longer. | `TestOverdueSpeechWaitsForAnOpenRecording` |
| `ReleasePaid` reads the plan itself and releases only a paid owner's held chunks, through `ProcessHeld`'s statement, oldest first at `PaidReleaseRate` seconds of audio per second. An unpaid owner gets `unpaid` with no receipt. A repeated key releases nothing; a new key finds `none`. `ProcessHeld` (rate 0) still releases everything at once. A dry run runs the same statement and rolls it back, writing no row or receipt. | `TestReleasePaidPacesOnlyAPaidOwnerOnce`, `TestLifecycleOnDemandAudio` |
| Usage checks one owner's pending files at most once a minute across replicas. Unchecked files keep their reservations at any age. Only a proved repeat releases the speech reservation. Deleting a conversation counts its pending speech once. | `TestDueScanSharedAcrossReplicas`, `TestDueScanRecoversAfterReplicaDisconnect`, `TestDueScanFinishesTruncatedHistoryOnNextPass`, `TestUnprovenSpeechKeepsReservationAfterADay`, `TestPurgeReturnsReservedSecondsTheConversationDidNotUse` in sessionprivacy and `TestDuePoolIsSeparateAndBounded`, `TestDuePoolBusyDoesNotDelayDeletion` in workerd |
| A BYOK-funded chunk (metadata `funding: byok`) is not held by platform entitlement and is not metered in `owner_usage`; a platform chunk in the same session keeps both. | `TestBYOKChunksBypassEntitlementHoldAndMetering` |
| Releasing a backlog counts its speech toward usage without adding it to fresh speech. | `TestProcessedSecondsComeOffOnce` |
| BYOK vendor settlements and expired BYOK grants keep their paid mark but add no owner usage. | `TestBYOKVendorAndExpiredGrantsAreNotMetered` |
| Only a committed backfill manifest has a receipt. A sealed epoch preserves it and a second owner cannot read it. | `TestBackfillReceiptSurvivesReplayAndSeal` |
| A Soniox staging path waits out the vendor lease, then goes to one sweeper per 15 minutes until its DELETE is confirmed. Rows hold no owner, so erasure keeps the duty. | `TestSonioxStagingWaitsForItsPassThenRetriesUntilForgotten`, `TestSonioxStagingOutlivesTheVendorPass` in workerd |
| `PromoteFinished` promotes only a finished recording whose latest revision is published with every chunk settled, and only under its current Finish. | `TestNativeRecordPublishesWithoutDebounceAndPromotesOnce`, `TestNativeFinishOrderingReopensPromotionOnlyForNewerFinish` in workerd |
| A chunk whose allowance hold ran out starts again when its audio is uploaded again. It takes the new copy, route and metadata, keeps its session and recording binding, and gets one new allowance decision with the rest of that upload. A stored copy under a hold is reused, and the new wait runs from this upload. A chunk whose stored copy is gone when a vendor worker reads it ends like an expired hold, gives its reserved minutes back, and may be sent again. A failure for any other reason keeps its state. | `TestExpiredHoldIsTranscribedWhenSentAgainWithMinutes`, `TestExpiredHoldIsHeldOnceWhenSentAgainWithoutMinutes`, `TestResendKeepsOtherFailuresOfHeldAudioClosed`, `TestAHeldCopySentAgainIsTranscribed`, `TestAHeldCopySentAgainWithoutMinutesGetsItsFullTime`, `TestAHeldCopyThatIsGoneMayBeSentAgain`, `TestAReplacedCopyIsNotTakenForGone` in workerd |
| Tombstoning a deleted session settles its unclaimable pending chunks and expired unauthorized reservations, `Release` settles chunks of already-deleted sessions directly to `failed`, and `SealEpoch` settles any pre-existing orphaned deleted-session chunks while still waiting on active/authorized leases and unfinished privacy purges. | `TestSealEpochSettlesOrphanedDeletedSessionChunks` |
| `SealEpochEarly` reports the receipts final without waiting for chunks, sessions or summaries, which finish in the sealed epoch. An unfinished purge still holds them back. A recording-policy refusal may seal; a deletion may not. | `TestEarlySealHandsOverReceiptsWhileTheEpochFinishes`, `TestEarlySealKeepsPrivacyRefusals`, `TestEarlySealReportsAFinishedDeletion` in workerd |
| The file speech an owner has waiting to be counted is read through a partial index, however long the owner's history. | `TestDueSpeechPlan` |
| A chunk row goes only when it is old, its audio state is final, no deletion, hold, purge, recording or debit still needs it, and its whole session is published and quiet. It counts as purged on its receipt. | `TestPruneChunksKeepsWhateverIsStillNeeded`, `TestPruneChunksAgeBoundaries`, `TestPrunableAudioStatesAreFinal`, `TestPrunedChunksKeepTheirReceipt` |
| One retention batch reads a fixed part of the table, deletes at most its row limit, waits for no lock and checks every row again once it holds them. A dry run changes nothing. | `TestPruneChunksPlan`, `TestPruneChunksIsBoundedAndEnds`, `TestPruneChunksSkipsLockedRows`, `TestPruneRechecksUnderTheLock`, `TestPruneChunksTimesOutCleanly` |

## Chunk retention

`PruneChunks` (`chunk_retention.go`) counts settled `session_chunks` rows, and deletes them only for
`workerd session-chunks-retention --execute`. See [workerd](../../../cmd/workerd/README.md#session-chunk-retention).

`staging_purge_at` is when a deletion of the stored copy is **due**, not when it happened. A purge clears it
together with `object_uri`, so a row that still has it is never deleted. Neither is a row with a held or
coldline copy, which only the row can find.

A row also stays for as long as the bucket may keep its copy or the phone's original file: 22 days until
January 28, 2027, whatever the setting says, then 8. Audio from the locked hours of December 2026 stays 62 days.

These rows are never deleted: silent pieces, failed pieces and everything else in their session, native
recordings, and finished pieces that no save has settled.

Once a row is gone:

- The conversation keeps its words, and the session row stays, so a later deletion still fences its time.
- An upload's status no longer counts the piece, and is absent when it was the last one.
- A phone that sends the same upload again is refused, as after a purge. If it cuts the same old audio into a
  **different** upload, the repeat check can no longer recognize it, and it is transcribed again.
- `session-pieces` no longer lists the piece, so a repair of a recording older than the window sees a gap.

Deleting rows makes their space reusable. It does not shrink the table's files.

## Playable audio

A session owes a save of its playable audio while `sessions.audio_retry_at` is set. Publishing a piece without saved
audio sets it and asks Python for a save, unless one is already out: later revisions wait for its answer, and a save
that never answers is asked for again after 15 minutes. Which pieces a save gets depends only on
`session_chunks.audio_state`, never on capture time, so a piece that finishes late or moves to another session is
included. NULL is a piece no save has settled. A conflict is not retried on a timer: comparing the same two pieces
again gives the same answer.

In pull mode, `ClaimAudio` walks `session_audio_age_cover` from the oldest write the bucket can still hold.
While that index is missing or not valid, it walks `session_audio_age` instead.
Settlement deleted most staged copies until December 23, 2026 at 04:29 UTC but left their names. Some
still exist and the row cannot tell which, so they keep their place in write order. The saver checks
each object once and settles a missing one for good.

The first page takes 256 pieces. After a page without waiting copies the next takes 8,192. Equal write
times stay together. The walk filters after the page limit, groups pieces by recording
and looks up each session by primary key. Owners with storage off, deletion in progress or a pending
staging purge are skipped without changing their retry marks. See the [claim order](../../../../backend/docs/listen_pusher_pipeline/audio-custody-and-playback.md#playback-saver-claims).

Each store remembers times only. It resumes at the first waiting copy, including a locked one, and
rewinds for a retry as soon as it is due. A refresh starts after 59 minutes so a mark added to an old
recording is seen within an hour. Concurrent claims can use the prior position until then.

The walk checks its five-second budget between pages. If it stops after advancing or taking leases,
workerd returns those leases and `"more": true`. A caller waiting on another cold walk can also get
that hint. The saver waits one second before checking its budget and asking again. A locked row alone
cannot trigger repeated short waits.

`TestAudioClaimPlan` covers a 4,000-piece recording behind 40,000 settled or deleted sessions.
`TestAudioClaimResumesAtPageBoundary` and `TestAudioClaimRefreshDoesNotBlockOrLoseItsPlace` check the
checkpoint and refresh. Workerd tests cover concurrent claims, retries, new marks and the retention change.

While its owner has storage off, a session is not claimed, asked for or counted as overdue, and a save that was still out
leaves it owed. It is claimed again once storage is on, if the staged copy has not expired
(`TestAudioFromBeforeStorageWentOffIsSavedOnceItIsOnAgain` in workerd).

A piece due for erasure (`staging_purge_at`) or without an object (erased) is never given to a save, also not after its
owner switched storage on again. Its words can't turn the conversation's cloud sync on either, whatever a save that was
still out answers. The erasure settles it as `sync_off` (`TestAPieceDueForErasureIsNotSavedOnceStorageIsOnAgain` in
workerd).

| `audio_state` | Meaning | Asked for again |
| --- | --- | --- |
| `saved` | Stored, or already there with the same start, length and content. Where a stored object is proven to be the first part of the piece, only the rest is added | No |
| `no_words` | The piece contributed no text | No |
| `no_retained_text` | None of its text is in the conversation | With the session's next save |
| `conflict` | Its name holds audio that is not proven to be the same or its first part. It is left alone | With the session's next save |
| `row_sync_off` | The conversation's own row has cloud sync off, so it could not be played there. A save corrects an off that only an old summary wrote. Also a conversation that is hidden as from before pairing | With the session's next save |
| `unlisted_card` | The conversation is a manually merged v3 card, which lists no audio saved under itself | With the session's next save |
| `staged_missing` | The staged copy is gone | No: nothing is left to save from |
| `gone`, `unsupported_protection` | The conversation was deleted, or the owner's current settings refuse a copy | No |
| `sync_off` | Storage was off when the piece arrived, or when its staged copy expired | No |

```sql
SELECT audio_state, count(*) FROM session_chunks WHERE audio_state NOT IN ('saved', 'no_words') GROUP BY 1;
```

## Summary readback

1. Release verifies manual migrations 015 and 020 and the serving Python receiver
   before installing enabled workerd. Intake enables [measurement](../../../../backend/docs/listen_pusher_pipeline/observability.md#go-batch-first-summary-cohorts)
   by default. Set `intake.summaryCohort=false` to disable it.
2. Follow the [Release-only readback](../../../cmd/workerd/README.md#release-only--one-go-batch-summary-cohort-sca-7612).
   Pin the ramp, workerd, sync and integration revisions from UTC start S
   through cutoff. Release runs the job once at or after S + 18 minutes.
   The job checks deletions in the same snapshot. A standalone query cannot
   establish coverage. Save the aggregates at cutoff.
3. For external_upload, check the original revision against the monitored image.
   Each row for [S, S + 15 minutes) must satisfy
   `on_time + late + pending + terminal + unobserved = eligible`. Exactly 180s is
   on time. A live SQL obligation awaiting dispatch or a committed retry is pending.
   Parked or deleted without delivery is terminal. Accepted without a delivery
   receipt stays unobserved. A null revision reports unstamped candidates separately.
   Hold on any missing coverage, empty result, unmatched observation, mixed revision,
   erasure gap, cohort leakage or failed reconciliation. Retain all groups.
4. Compare committed attempts, committed retry markers and delivery p50/p90 separately.
   Each first dispatch commits either a retry or a final disposition. The report
   adds one to the retry count for a finalized request. A late rebuild never
   changes this total. The separate `summary_attempts` column limits late rebuilds.
   Also report GMP increases over matched windows for `omi_go_batch_session_steps_total`
   (summarize), `omi_batch_rollout_session_settlements_total` (Go) and
   `omi_go_summary_callback_total`. A rolled-back dispatch may still appear in GMP.
   None of these event-time totals supplies the cohort denominator.

Only measured workerd admissions preserve a close when a chunk beats the poll.
The apid upload login cannot write cohort columns. Hold any window where an
unmeasured writer could have moved an eligible close before its first stamp.

Keep Python's outbox consumer until replacement execution is durable and idempotent,
custody and cost checks pass, pending retries drain and matched settlements and
latency qualify. See `TestSummaryCohortReadback`, `TestSummaryCohortFinishReplacement`
and `TestSummaryCohortSurvivesReopenAndRestart`.
