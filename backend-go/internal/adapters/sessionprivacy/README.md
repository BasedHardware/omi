# Session privacy adapter

| Contract | Test |
| --- | --- |
| Newer Firestore revisions win over late notices of the same generation | `TestLatestNoticeWins` |
| The backstop visits owners with unpublished work or deferred staging cleanup, including a paid chunk fenced by a legacy notice on a published session | `TestRefreshSelectsOnlyInflightOwners` |
| An owner whose settled chunks keep staged audio is read once every four hours, so a lost refusal still erases that audio | `TestRefreshFindsLostRefusalForRetainedAudio` |
| So is an owner of hidden words, however old they are | `TestRefreshFindsLostRefusalForHiddenWords` |
| A conversation purge keeps retryable SQL references until storage is gone, preserves other owners, and fences replayed captures | `TestPurgeKeepsRowsUntilObjectsAreGoneAndFencesReplay` |
| A refused upload is told to retry only while a purge is not fenced yet, or while the authority shows no lasting refusal of its owner. Any lasting reason stays final and wins. Which uploads are refused does not change | `TestUploadRefusalSaysWhetherItCanLift`, `TestOwnerRefusalLiftsOnlyWithoutALastingReason` and `TestPendingUploadGetsItsAnswerOnceThePurgeIsFenced` in workerd |
| Closing a conversation answers no while it has audio waiting or words published by nobody for under a week. Afterwards new audio starts another session, and a purge refuses only the closed range | `TestCloseWaitsForUnfinishedSpeechThenPurgesOnlyItsRange` and `TestConversationCloseAnswersWhetherSpeechWaits` in workerd |
| Account deletion queues an owner prefix purge even if no session was committed | `TestDeletingNoticeQueuesOwnerWithoutSessionRows` |
| Account deletion waits until work already leased can no longer write | `TestAccountPurgeWaitsForLeasedWork` |
| Every cleanup reads the owner's legal hold right before it erases. An active hold or an unreadable one keeps the data; a released hold lets the cleanup finish | `TestPurgeWaitsForLegalHoldAndFinishesAfterRelease` and `TestPurgeWaitsWhenHoldAuthorityIsUnreadable` in workerd |
| The hold read also takes `go_session_erase_gates/{uid}`, which rejects a new hold until the erase has committed. It blocks no other writer | `TestEraseHoldsItsGateUntilItCommits` in workerd and `test_live_session_erase_gate_rejects_only_a_new_hold` in backend |
| A gate covers about five seconds of work. A larger purge continues in a new slice with a new hold read | `TestLargePurgeReadsTheHoldForEverySlice` |
| A gate left by a crash, or kept because a delete's result is unknown, expires after 20 seconds. It delays only its own owner | `TestLeftoverEraseGateDelaysOnlyItsOwner` and `TestUnknownDeleteLeavesTheGateToExpire` in workerd |
| Purging a piece cancels the receipt of every upload that brought it. An upload that only covered the piece (SCA-10803) keeps its receipt while a piece of its own is left, so the phone can still retry that audio | `TestDeletingACoveredRecordingKeepsTheRetryOfTheNewAudio` in workerd |
| A purge that publication inferred erases only after the conversation itself is confirmed deleted or the owner's queue is erased. An account deletion that can be cancelled is neither | `TestGracePurgeThenCancelKeepsEverything`, `TestGracePurgeThenWipeErases` and `TestErasedQueueFinishesTheRemainingPurge` in workerd |
| A row that waits or fails is backed off with its reason and does not stop later rows or later kinds of cleanup | `TestStuckPurgeDoesNotStopLaterCleanup` in workerd |
| A refusal under a legal hold keeps a transcribed chunk's audio until the hold is released | `TestCompletedChunkAudioIsErasedAfterARefusal` in workerd |
| E2EE retires outstanding chunks, retains upload receipts, and retries chunk-scoped staging cleanup after a restore | `TestWorkerPurgesRefusedStaging` in workerd |
| Cloud sync off stops keeping audio, not the transcription of audio already accepted. Waiting, held and running chunks and unpublished text stay and are published. Transcribed audio goes at once, and later audio goes when it is transcribed. Failed chunks keep their audio until the bucket's age rule | `TestCloudSyncOffKeepsAcceptedAudioUntilItIsTranscribed`, `TestCloudSyncOffPublishesAcceptedRecordingThenErasesItsAudio` in workerd |
| Cloud sync off refuses new uploads and erases the staged parts of an unfinished one. Turning it on admits them again | `TestCloudSyncOffRefusesNewUploadsUntilItIsOn`, `TestCloudSyncOffAdmitsNothingNew` in workerd |
| A deletion after cloud sync off erases everything, and a deletion grace period stops the accepted work without erasing it | `TestDeletionAfterCloudSyncOffErasesEverything`, `TestAccountDeletionAfterCloudSyncOff` in workerd |
| The push and the refresh tell cloud sync off (`go_sync_off`) from E2EE. A projection without the reason is treated as E2EE, and the reason counts only while the account itself is not on E2EE or moving to it, because an older Python server leaves it behind | `TestRefreshTellsCloudSyncOffFromOtherRefusals` and `test_notice_tells_cloud_sync_off_from_a_refusal` in backend |
| When cloud sync is off and the account itself cannot be read, nothing is allowed. Cloud sync off alone waits for the next push or refresh. A grace period or a running cleanup is refused at once without the audio cleanup, which a later refresh can add | `TestRefreshWithoutAnAccountAnswer` and `test_unreadable_account_never_allows_and_never_delays_a_refusal` in backend |
| A deletion grace period fences compute and permits unpaid work to resume on restore | `TestDeletionGraceStopsAdmissionAndComputeAndRevokesReservations` in workerd |
| Conversation deletion, account wipe, E2EE and cloud sync off erase the kept audio of completed chunks | `TestEveryPurgeErasesACompletedChunksAudio` |
| Words that a deletion hid (`hidden_speech`) go with the account, and with the person's own deletion of the conversation they were hidden from (`DeleteHidden`). Their term ends them an hour after `hidden_until` (`EndHidden`), and no setting of the account ends it early. It does not end for an account on the operators' list or one that is being deleted, for a deletion that was opened or whose mark is gone, or without a fresh list. E2EE and cloud sync off remove the copy of their sound, and none is made after that. No other purge takes them. A legal hold stops all of it | `TestHiddenWordsGoOnlyWithTheAccount`, `TestTheOwnersDeletionErasesHiddenWords`, `TestRefusedStorageRemovesTheSoundOfHiddenWords`, `TestCloudSyncOffLeavesNoSoundOfHiddenWords`, `TestNoSettingEndsTheTermEarly`, `TestAChangeOfProtectionLeavesHiddenWords`, `TestHiddenWordsAreErasedWhenTheirTermIsOver`, `TestTheEndLooksAgainBeforeItErases`, `TestWordsWhoseMarkIsGoneAreNeitherShownNorErased`, `TestTheListKeepsHiddenWordsAndTheirSound` and `TestALegalHoldKeepsHiddenWordsAndTheirSound` in workerd |
| Hidden words that are still there 27 days after they were hidden count as late (kind `hidden_term`), by what stops their end. Every term is over after 26 days | `TestWordsWhoseMarkIsGoneAreNeitherShownNorErased`, `TestTheListKeepsHiddenWordsAndTheirSound` and `TestHowLongHiddenWordsCanBeBroughtBack` in workerd |
| Staging cleanup checks the exact chunk prefix and object generation | `TestStagingRemovesOnlyExactVersionInChunkPrefix` in batchobjects |
| A refusal fence keeps a revoked grant's paid mark but meters nothing in `owner_usage`; only a completed chunk counts | `TestRefusalFenceMetersNothing` |
| Every refusal (E2EE, deletion grace) takes transcript text out of publication at once, and the next cleanup pass erases it. This covers the owner's fenced and failed chunks; E2EE also covers settled text the session never flushed; published chunks and other owners keep theirs | `TestRefusalErasesUnpublishedVendorText` |
| Withheld text under a legal hold, or an unreadable one, is kept and never published. It does not delay another owner's erase | `TestWithheldTextWaitsForLegalHold` |
| Retired empty sessions leave the batch while drained zero-revision placeholders remain eligible for cleanup | `TestPublicationTargetsSkipRetiredAndRecoverFailedPlaceholder` |
| Privacy fences and GPU entitlement checks apply before the batch limit, with BYOK still eligible | `TestPublicationTargetsFilterBeforeLimit` |
| Bounded worker discovery matches replay eligibility and walks beyond refused rows | `TestPublicationPageMatchesReplayEligibility` |
| A parked (free-plan or unfunded) chunk opens no placeholder until released, and never lets drain retire an existing one | `TestPublicationSkipsParkedCompute` |
| A pending Firestore account deletion defers publication for every session kind. Cancellation permits publication and a later recording purge still drains. | `TestCancelledOwnerDeletion` in workerd |
| A conversation purge pages its chunks by owner, never joining or sorting the whole chunk table | `TestPurgeChunksPlan` |
| Each discovery window uses its existing Postgres index | `TestPublicationPageBoundsDiscovery` |
| Purging a named recording after an unacknowledged initialization retires all untouched placeholders and preserves edits across cleanup retries | `TestNamedPurgeAfterLostInitialize` in workerd |
| A notice or Firestore tombstone for an unacknowledged standalone retires its transcript and keeps the original recording. | `TestStandaloneDeletedBeforeInitializeAcknowledgement` in workerd |
| A create that never landed is made again under the same ID, and never becomes a second conversation. | `TestExternalInitializeUnavailable`, `TestLateRetryFindsTheLandedConversation` and `TestSecondInitializeCannotCreateAnotherConversation` in workerd |
| A tombstone, or a purge notice before or after delivery, stops a retry from creating a deleted conversation again, whenever it lands. This covers standalone, named and device-matched uploads. | `TestExpiredInitializeNeverRestoresADeletion` in workerd |
| Late text reopens an empty session. A lost device match still waits if deletion evidence is incomplete or a deletion could cover the recording. | `TestHiddenTextReachesOneConversation`, `TestHiddenLiveTextWaitsForPossibleDeletion`, `TestLostMatchDeletionWindow`, `TestLostMatchMergedThenDeleted` and `TestResultReopensAnEmptySession` in workerd, `TestLostMatchRequiresCompleteDeletionPage` in batchconv, `TestEmptyCloseNeverHidesAJoiningChunk` in sessionstore |
| A pre-commit refusal allows initialization to start over at once. | `TestExternalInitializePolicyRefusal` in workerd |
| An inferred purge follows a merged conversation: a live survivor erases nothing and keeps the row waiting, and deleting the survivor or the account still erases it | `TestMergedConversationIsNotPurged` and `TestInferredPurgeErasesRealDeletions` in workerd |
| A standalone purge blocks replay of every admitted chunk before, during and after removal. The existing time window applies to targetless captures. | `TestNamedStandaloneReplayAfterLostReply` in workerd |

Cleanup waits have a reason, saved on the row for the backlog
metric: `held`, `owner_deleting` and `restore` are correct waits and retry hourly.
`storage_error` and `unknown` are failures and retry after a tenth of their age,
from 30 seconds to 15 minutes. `restore` is an inferred purge whose conversation
turned out to be live. It erases nothing and keeps its row until the session is
returned to work. Every other unfinished purge keeps the owner's epoch from draining.

A device match commits only the native conversation ID under
`users/{uid}/sync_device_bindings/{session_id}` alongside its live binding.
Recovery checks that ID for a tombstone, explicit notice or soft deletion.
A missing conversation alone leaves the session pending. A confirmed
deletion queues the session ID even if the native purge already finished.
First flush, empty discard and conversation purge retire the lookup. Account
erasure covers it in the user subtree. See `TestDeviceDeletionAfterLostInitialize`,
`TestRecoveredDeviceBindingRetiredOnFlush` and `TestDevicePurgeBeforeFirstFlushRetriesCleanup`.
`TestNamedDeletionBeforeFirstInitialize` covers a named tombstone before binding.

For named external uploads, the generated conversation ID identifies the
initiating chunk. During a purge the chunk table identifies later members.
When each additional member is removed, the same transaction saves a
finished `chunk/<key>` fence in `session_privacy_purges`. The slash cannot
occur in a conversation ID. This owner-scoped digest has no capture range
or pending cleanup and goes away with the owner's purge. It cannot match
different audio or a changed capture start.
