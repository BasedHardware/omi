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
| A conversation purge pages its chunks by owner, never joining or sorting the whole chunk table | `TestPurgeChunksPlan` |
| Each discovery window uses its existing Postgres index | `TestPublicationPageBoundsDiscovery` |
| Purging a named recording after an unacknowledged initialization retires all untouched placeholders and preserves edits across cleanup retries | `TestNamedPurgeAfterLostInitialize` in workerd |
| Deletion of an unacknowledged standalone removes its transcript even after a lost notice. The original survives and the initiating upload cannot be replayed. | `TestStandaloneDeletedBeforeInitializeAcknowledgement` in workerd |
