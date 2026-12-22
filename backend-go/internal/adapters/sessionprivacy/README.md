# Session privacy adapter

| Contract | Test |
| --- | --- |
| Newer Firestore revisions win over late notices of the same generation | `TestLatestNoticeWins` |
| The backstop visits owners with unpublished work or deferred staging cleanup, including a paid chunk fenced by a legacy notice on a published session | `TestRefreshSelectsOnlyInflightOwners` |
| A conversation purge keeps retryable SQL references until storage is gone, preserves other owners, and fences replayed captures | `TestPurgeKeepsRowsUntilObjectsAreGoneAndFencesReplay` |
| Account deletion queues an owner prefix purge even if no session was committed | `TestDeletingNoticeQueuesOwnerWithoutSessionRows` |
| E2EE and sync-off retire outstanding chunks, retain upload receipts, and retry chunk-scoped staging cleanup after a restore | `TestWorkerPurgesRefusedStaging` in workerd |
| A deletion grace period fences compute and permits unpaid work to resume on restore | `TestDeletionGraceStopsAdmissionAndComputeAndRevokesReservations` in workerd |
| Staging cleanup checks the exact chunk prefix and object generation | `TestStagingRemovesOnlyExactVersionInChunkPrefix` in batchobjects |
| A refusal fence keeps a revoked BYOK grant's paid mark but meters only platform grants in `owner_usage` | `TestRefusalFenceMetersOnlyPlatformGrants` |
| Every refusal (E2EE, sync-off, deletion grace) erases transcript text from the owner's fenced and failed chunks; E2EE and sync-off also erase settled text the session never flushed; published chunks and other owners keep theirs | `TestRefusalErasesUnpublishedVendorText` |
| Retired empty sessions leave the batch while drained zero-revision placeholders remain eligible for cleanup | `TestPublicationTargetsSkipRetiredAndRecoverFailedPlaceholder` |
| Privacy fences and GPU entitlement checks apply before the batch limit, with BYOK still eligible | `TestPublicationTargetsFilterBeforeLimit` |
| Bounded worker discovery matches replay eligibility and walks beyond refused rows | `TestPublicationPageMatchesReplayEligibility` |
| A parked (free-plan or unfunded) chunk opens no placeholder until released, and never lets drain retire an existing one | `TestPublicationSkipsParkedCompute` |
| A pending Firestore account deletion defers external publication. Cancellation permits publication and a later recording purge still drains. | `TestCancelledOwnerDeletion` in workerd |
| A conversation purge pages its chunks by owner, never joining or sorting the whole chunk table | `TestPurgeChunksPlan` |
| Each discovery window uses its existing Postgres index | `TestPublicationPageBoundsDiscovery` |
| Purging a named recording after an unacknowledged initialization retires all untouched placeholders and preserves edits across cleanup retries | `TestNamedPurgeAfterLostInitialize` in workerd |
| A notice or Firestore tombstone for an unacknowledged standalone retires its transcript and keeps the original recording. | `TestStandaloneDeletedBeforeInitializeAcknowledgement` in workerd |
| A create that never landed is made again under the same ID, and never becomes a second conversation. | `TestExternalInitializeUnavailable`, `TestLateRetryFindsTheLandedConversation` and `TestSecondInitializeCannotCreateAnotherConversation` in workerd |
| A tombstone, or a purge notice before or after delivery, stops a retry from creating a deleted conversation again, whenever it lands. This covers standalone, named and device-matched uploads. | `TestExpiredInitializeNeverRestoresADeletion` in workerd |
| A session closed as empty never hides a chunk's text, and one that lost its recording waits when the owner has deleted anything since. | `TestHiddenTextReachesOneConversation`, `TestHiddenLiveTextWaitsForAnyDeletion` and `TestResultReopensAnEmptySession` in workerd, `TestEmptyCloseNeverHidesAJoiningChunk` in sessionstore |
| A pre-commit refusal allows initialization to start over at once. | `TestExternalInitializePolicyRefusal` in workerd |
| A standalone purge blocks replay of every admitted chunk before, during and after removal. The existing time window applies to targetless captures. | `TestNamedStandaloneReplayAfterLostReply` in workerd |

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
