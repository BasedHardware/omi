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
| Two transient vendor failures settle a piece immediately. Only a new pair of errors schedules one final send 24 hours later. The leader reopens at most ten hours per rolling day. Final words can join a visible conversation without reopening its notes. | `TestSecondErrorEligibility`, `TestSecondErrorFinalOutcomes`, `TestSecondErrorRollingBudget`, `TestSecondErrorLiveFences`, `TestSecondErrorOffAndLegacy`, `TestSecondErrorWordsLeaveFinishedNotesAlone` in workerd |
| A refused owner cannot admit or compute, and previously issued reservations are revoked. | `TestDeletionGraceStopsAdmissionAndComputeAndRevokesReservations` and `TestWorkerPurgesRefusedStaging` in workerd |
| Admission requests with the same chunk manifest append to one receipt. | `TestSessionAdmissionAppendsToOneHandleAcrossRequests` in workerd |
| An upload may name held chunks as covered (SCA-10803): the edge proved its samples identical to them and sends no audio for them. The receipt follows those chunks. Only an already transcribed (`complete`) ordinary upload of the same epoch, not reopened by a phone retry, in a session `visibleSession` admits, can be covered; audio still being transcribed is sent whole. Otherwise, or when workerd already has one of the upload's own pieces, the whole admission is refused with `covered_changed` and the edge sends the audio again. `RepeatCandidates` offers only the same owner, device, source, lock and privacy generation, with a trusted clock. A retry whose receipt exists gets `RepeatReceipt`, that receipt's own pieces in any state, so it is cut the same way without stored audio and its failed audio can be transcribed again. | `TestRebundledFileIsNotTranscribedTwice`, `TestRepeatOfAudioStillBeingTranscribedIsSentWhole`, `TestOnlyTranscribedAudioIsCovered`, `TestHiddenSessionsAreNeverCovered`, `TestRepeatChainCoversEachHeldPiece`, `TestRepeatCandidatesKeepTheirScope`, `TestRepeatOfDeletedRecordingIsRefused`, `TestRepeatCannotCoverUncommittedAudio`, `TestRepeatRetryKeepsItsReceipt`, `TestRetryOfAFailedUploadIsCutByItsOwnReceipt`, `TestReceiptBeforeCommitAndAfterAPurge`, `TestTrimmedUploadIsRefusedWhenItsNewPieceIsAlreadyKnown`, `TestSessionRepeatAdmitsAnUploadOfOnlyHeldAudio` in workerd |
| An upload poll reads its tenant's chunk states and original file count. | `TestSilentUploadStatusIsTerminalAndTenantScoped` |
| An upload poll (`Status`, `Finished`) reads only its upload's chunks through `session_upload_lookup` (GIN fastupdate off to avoid scanning a pending list), never every chunk of the owner, and every tenant-scoped read probes `queue_tenants` by key: its `uid` has the database collation, `session_chunks.uid` has `"C"`, so it is compared with the parameter or an explicit `COLLATE "default"`. | `TestUploadStatusPlans`, `TestUploadLookupFastUpdateOff` |
| Out-of-order completions publish in capture order. Idle summary runs once for the words it covers. A deleted conversation stays absent. A parked free-plan chunk opens no placeholder until released. | `TestSessionPublicationAndSummaryOnPostgresAndFirestore` in workerd |
| Words that reach an uploaded conversation after its notes were requested reopen the request in the flush that stores them, 10 quiet minutes later and at least 30 minutes after the last such request. Silence, failures, refused words and repeated settlements reopen nothing. The fifth late request is the last: later words stay in the transcript only, and `summary_disposition='late_capped'` marks the session. `summary_attempts` counts the late requests that the outbox took, not refused ones or words that join a run which waits for the daily limit. A reopened session holds an epoch seal only until its request. | `TestLateWordsAskForNotesOnceAfterTheQuietPeriod`, `TestOnlyNewWordsReopenNotes`, `TestLateNotesAreSpacedAndLimitedPerConversation`, `TestWordsThatMakeNoLateRequestAreNotCounted`, `TestReopenedNotesDoNotCrowdOutNewSessions` in sessionprivacy, `TestLateWordsReachTheNotes` in workerd |
| Kinds never share a session: capture-gap binding joins only the chunk's kind, a conversation target belongs to one kind, and a chunk key cannot be replayed as another kind. Record kinds carry sealed ranges that hold every chunk; only a native recording carries a Finish. | `TestRecordKindsKeepTheirOwnSessionsAndEvidence` |
| A malformed Finish stays unpromoted while the worker promotes a healthy recording on the same page. | `TestPromotionPassesUnreadableFinishes` |
| A later Finish revision or reseal replaces the Finish and reopens its promotion; an older offer is kept out; a same-revision conflict is refused. A promotion is recorded once. | `TestNativeFinishIsOrderedAndPromotionIsRecordedOnce` |
| A finished, drained recording publishes without the debounce and summarizes once its promotion is recorded. | `TestFinishedRecordingPublishesAndSummarizesWithoutIdle` |
| Seconds left in a month go to the oldest held chunks, after an upload that brought a decision and after a settlement, in the month that either was charged to. A chunk whose audio a conversation already has is set aside and never charged. | `TestAnUploadDoesNotChargeHeldAudioThatAConversationHas`, `TestASettlementDoesNotChargeHeldAudioThatAConversationHas`, `TestHeldAudioStaysHeldWhileItsRecordingsCannotBeRead`, `TestALongRepeatDoesNotKeepOtherHeldAudioWaiting`, `TestAnExpiredHoldDoesNotKeepOtherHeldAudioWaiting`, `TestHeldAudioIsReleasedInTheMonthOfTheDecision` |
| Every five minutes workerd checks up to ten owners whose phone files have awaited a `speech_due` decision for at least two hours, even if they stop recording. | `TestOverdueSpeech`, `TestOverdueSpeechPassesBlockedOwners`, `TestOverdueSpeechConcurrent`, `TestOverdueSpeechContinuesAfterOwnerError` |
| `ReleasePaid` reads the plan itself and releases only a paid owner's held chunks, through `ProcessHeld`'s statement, oldest first at `PaidReleaseRate` seconds of audio per second. An unpaid owner gets `unpaid` with no receipt. A repeated key releases nothing; a new key finds `none`. `ProcessHeld` (rate 0) still releases everything at once. A dry run runs the same statement and rolls it back, writing no row or receipt. | `TestReleasePaidPacesOnlyAPaidOwnerOnce`, `TestLifecycleOnDemandAudio` |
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

## Playable audio

A session owes a save of its playable audio while `sessions.audio_retry_at` is set. Publishing a piece without saved
audio sets it and asks Python for a save, unless one is already out: later revisions wait for its answer, and a save
that never answers is asked for again after 15 minutes. Which pieces a save gets depends only on
`session_chunks.audio_state`, never on capture time, so a piece that finishes late or moves to another session is
included. NULL is a piece no save has settled. A conflict is not retried on a timer: comparing the same two pieces
again gives the same answer.

In `pull_listed` every selection of a claim skips refused owners and matches for the owner, session or conversation in
the current leave-out file: copies about to expire, new recordings and the longest owed. A later match returns a gone page so the saver discards earlier pages. Hand-back
and settlement also recheck the list and leave the retry in place. A settlement names the conversation the audio is
saved in when a merge made that another one, and a match for it counts too. `OwedAudio` leaves out what the list does.

No audio is saved of a session with a chunk of an upload that its owner asked to delete. Marks on the chunks alone can
only refuse: a request can come before a chunk, so `Store.DeletionRequests` answers from what is kept of each request,
once when pieces are handed out and again when they are recorded, under the lock of the owner's privacy changes. Without
such a reader no save is claimed, offered or listed.

A save records its pieces, then looks once more whether the owner deleted a card. `SettleAudio` therefore writes the next
save (`audio_retry_at`) together with the states, so a save that dies between the two is followed by another one. For
that, a save can also ask for the saved pieces (`saved`). `RecordedPieces` names the recorded ones of a session whatever
happened to it since, so that only audio nobody recorded is erased.

A card deleted after the last save of its recording makes the session owe one more
([change note](../../../../backend/docs/listen_pusher_pipeline/changes/2026-12-28-deleted-card-owes-save.md)). The owner's
delete keeps the recording on its own later erasures in Python, whose first pass names it to workerd (`OweCutAudio`). Only a session that can have
stored audio is marked, so nothing is saved for the first time because of a deletion; the mark is due at once and never
moves an earlier one. A save that ends keeps a mark that came during it. Whoever claims owed sessions picks it up; with
the general save switched off it waits (`TestADeletedPartMakesItsSavedSessionOweASave`,
`TestADeletedPartNeverPostponesASave`, `TestASaveDoesNotSettleADeletionThatCameDuringIt`,
`TestADeletedPartIsSavedOnlyByTheGeneralSave` in workerd).

`waitingAudio` keeps the place of the first waiting session in process memory (`audioPlace`), so that a claim does not
walk past every older settled piece again. It never decides who may be claimed: `expiringAudio` checks each session.

A piece due for erasure (`staging_purge_at`) or without an object (erased) is never given to a save to be stored, also not
after its owner switched storage on again. One that was saved before is still listed for a save that asks for the saved
pieces, so that a deletion can be cut out of its sound. Its words can't turn the conversation's cloud sync on either,
whatever a save that was still out answers. The erasure settles it as `sync_off`
(`TestAPieceDueForErasureIsNotSavedOnceStorageIsOnAgain` in workerd).

| `audio_state` | Meaning | Asked for again |
| --- | --- | --- |
| `saved` | Stored, or already there with the same start, length and content. Where a stored object is proven to be the first part of the piece, only the rest is added | No, but a save looks at it again once a card in its time was deleted |
| `no_words` | The piece contributed no text | No |
| `no_retained_text` | None of its text is in the conversation | With the session's next save |
| `conflict` | Its name holds audio that is not proven to be the same or its first part. It is left alone | With the session's next save |
| `row_sync_off` | The conversation's own row has cloud sync off, so it could not be played there. A save corrects an off that only an old summary wrote. Also a conversation that is hidden as from before pairing | With the session's next save |
| `unlisted_card` | The conversation is a manually merged v3 card, which lists no audio saved under itself | With the session's next save |
| `staged_missing` | The staged copy is gone | No: nothing is left to save from. Like `saved`, a save looks at it again once a card in its time was deleted: one that died can have stored it |
| `gone`, `sync_off`, `unsupported_protection` | The conversation was deleted, or the owner's current settings refuse a copy | No |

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
