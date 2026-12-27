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
| A chunk whose allowance hold ran out starts again when its audio is uploaded again. It takes the new copy, route and metadata, keeps its session and recording binding, and gets one new allowance decision with the rest of that upload. A stored copy under a hold is reused, and the new wait runs from this upload. A chunk whose stored copy is gone when a vendor worker reads it ends like an expired hold, gives its reserved minutes back, and may be sent again, also when a cleanup of the owner is in the way at the last attempt. A last vendor claim without a saved job that ends before its grant, because its worker died or could not hand it back, ends its chunk the same way; its reserved minutes go back with the next upload or correction of the month, and a release does not start it again. A failure for any other reason keeps its state. | `TestExpiredHoldIsTranscribedWhenSentAgainWithMinutes`, `TestExpiredHoldIsHeldOnceWhenSentAgainWithoutMinutes`, `TestResendKeepsOtherFailuresOfHeldAudioClosed`, `TestAHeldCopySentAgainIsTranscribed`, `TestAHeldCopySentAgainWithoutMinutesGetsItsFullTime`, `TestAHeldCopyThatIsGoneMayBeSentAgain`, `TestAReplacedCopyIsNotTakenForGone`, `TestACopyThatIsGoneMayBeSentAgainAfterACleanupOnItsLastTry`, `TestALastTryThatWasNeverGrantedLeavesTheRecordingToThePhone`, `TestALastTryDoesNotReopenWhatIsOver` in workerd, `TestAReleaseLeavesAChunkWithoutAttemptsToANewUpload` |
| Tombstoning a deleted session settles its unclaimable pending chunks and expired unauthorized reservations, `Release` settles chunks of already-deleted sessions directly to `failed`, and `SealEpoch` settles any pre-existing orphaned deleted-session chunks while still waiting on active/authorized leases and unfinished privacy purges. | `TestSealEpochSettlesOrphanedDeletedSessionChunks` |
| `SealEpochEarly` reports the receipts final without waiting for chunks, sessions or summaries, which finish in the sealed epoch. An unfinished purge still holds them back. A recording-policy refusal may seal; a deletion may not. | `TestEarlySealHandsOverReceiptsWhileTheEpochFinishes`, `TestEarlySealKeepsPrivacyRefusals`, `TestEarlySealReportsAFinishedDeletion` in workerd |
| The file speech an owner has waiting to be counted is read through a partial index, however long the owner's history. | `TestDueSpeechPlan` |

## Lock order

A transaction that needs several of these rows takes them in this order:

1. `queue_tenants`: admissions and releases of one owner take turns.
2. `sessions`: a publication holds this one while it writes to Firestore.
3. `session_chunks`
4. `owner_usage`, then `session_audio_reservations`

Two writers that disagree deadlock, and Postgres kills one of them. The same holds within one table: a writer that
takes several rows takes them by id. A release of held audio goes by capture time, so it first locks every held chunk
of the owner by key (`lockHeld`), as a deletion does, and a refusal locks all chunks that its steps may change. Of two
sessions where one follows the other, the closed one comes first (`session.LockOrder`), because a closing recording goes
from its session to the successor, whose id is a hash and can sort before its own. A poll that takes a chunk and its session together uses `SKIP LOCKED` on both, and
the expiry that runs with a claim (`expireClaims`) leaves a busy chunk to the next claim. A repeated external upload locks failed sessions before binding fresh chunks to possible
successors. An eligible expired chunk makes its empty session available to adjacent chunks in that upload. Only
after binding does the first refund lock completed chunks from other sessions in the same month. After a vendor send, replacing a copy
keeps the remaining vendor and its speech spans, including after an empty Modulate reply. A saved vendor job or the paid mark of a discarded reply prevents reopening even if the last lease expired before grant.
A temporary privacy refusal preserves the paid mark when it drops an expiring Soniox job.
The ordinary retry can still run after the block lifts. The mark alone adds no owner usage.
A native recording upload that combines a fresh successor with a repeated older chunk still locks in upload order. It can deadlock with publication of the older session.
During version overlap, Settle retries a PostgreSQL deadlock abort once with the same grant and result. It cannot
retry a transaction aborted in a different process. Upgrade all apid instances before workerd and roll back in reverse.
The tests are in `reopen_order_test.go`, `lock_order_test.go`, `lock_rows_test.go`, `lock_chunks_test.go`, `cleanup_lock_test.go` and `cover_lock_test.go`.

An answer to a paid call (`RecordVendorReceipt`, `Settle`, `ReplayVendorReceipt`) locks its session first and then reads
the deletion in a new statement (`lockSettling`). A deletion notice locks the sessions it names before it is stored, and
a fence or a publication that finds its card deleted holds the session too. So one of them commits first. Either the text
was there before the deletion, whose cleanup erases it, or the answer closes its chunk as `failed`: the paid mark stays,
and no text, usage, vendor job or reserved seconds do (`refuseErased`). A replay passes over a busy session. An account
deletion or a refusal ends open grants under the chunk's lock, so a later answer finds none. One edge is left to the
cleanup and the publication check: a publication that finds a card deleted locks its own session, not other sessions of
phone files that name the same card. The tests are in `session_reply_deletion_test.go` in workerd.

Four places go back, each for a stated reason:

- The recovery of interrupted work (`recover.go`) reopens a failed chunk and touches its session last. It takes only
  published sessions, and the one writer that takes a failed chunk while it holds a session is a first publication.
- A release corrects the month's reservation for finished chunks, then takes waiting ones. A settle holds neither
  kind, and every other writer of both holds `queue_tenants`, except the cleanup below.
- A failed chunk that gets another try takes its month back (`retake`) before the next chunk is taken. A settle that
  corrects the month never holds a failed chunk, and the other writers hold `queue_tenants`.
- The cleanup of a deleted session locks the session, then removes its chunks one by one and gives back what each one
  reserved. It holds the owner's privacy lock alone. An upload and a paid release share that lock. A release
  after a settle, the late count of a phone file (`decideSpeech`) and the closing of a chunk whose copy is gone
  (`CloseCopyGone`) give up when it is taken, and a later one tries again. `CloseCopyGone` hands its claim back
  without the attempt, so a cleanup can't use up the chunk's last one. The owner's own Process choice
  (`ProcessHeld`) does not take it yet.

## A deletion nobody asked for

A publication that does not find its card marks the recording deleted and queues a cleanup with `inferred=true`. The
notice of a real deletion can be late, so the mark counts at once: answers are refused without their text, waiting pieces
end as `failed` and new audio is refused. The cleanup then reads the card (`verify` in workerd). When the card is alive it
erases nothing and waits with `restore`. No code ever clears the mark, because a notice could still be on its way.

- **Seen by**: `omi_session_inferred_deletion_refusals_total{route,paid}` counts refused sends and replies when only a missing
  card indicated deletion. It excludes waiting pieces closed before a claim. `paid="true"` is a reply that we paid for and threw away. The alert
  `omi-go-session-inferred-deletion` fires on the first one, and while a card waits with `restore`. A deletion whose notice
  comes late counts too, so a count alone does not prove a wrong mark. `restore` means the last check found a live card.
- **Returned by**: `inferred_deletion_return.sql`, by hand, for one card, with an approval of its own. It refuses unless the
  cleanup read the card alive within the last hour, and when a notice, cloud sync off, an account deletion, a retention
  block or a handback to Python covers the recording. A legal hold does not stop it, as it erases nothing.
- **Money**: a closed piece was never counted for its owner. It is counted once, when it completes after the return, and
  the return takes the month's reserved seconds again only if they had been given back. We pay a second time for a reply
  that was thrown away.
- **Limits**: a piece comes back only while its staged audio exists, which the bucket deletes by age. A failed piece gets new
  attempts subject to its original allowance deadline. Expired holds still require a fresh upload. Journal and held-backfill audio stays closed and has its own
  handback. A phone that was refused keeps its file and does not send it again on its own. A mark without a card id has no
  cleanup row, so this file refuses it. After the return, a publication that again does not find the card marks it again.

The tests are in `session_inferred_return_test.go` in workerd. They run the operator's file itself, and compare a returned
recording with one that was never marked: the same words, usage and reserved seconds.

## Playable audio

A session owes a save of its playable audio while `sessions.audio_retry_at` is set. Publishing a piece without saved
audio sets it and asks Python for a save, unless one is already out: later revisions wait for its answer, and a save
that never answers is asked for again after 15 minutes. Which pieces a save gets depends only on
`session_chunks.audio_state`, never on capture time, so a piece that finishes late or moves to another session is
included. NULL is a piece no save has settled. A conflict is not retried on a timer: comparing the same two pieces
again gives the same answer.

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
