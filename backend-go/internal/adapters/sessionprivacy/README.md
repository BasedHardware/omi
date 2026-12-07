# Session privacy adapter

| Contract | Test |
| --- | --- |
| Newer Firestore revisions win over late notices of the same generation | `TestLatestNoticeWins` |
| The backstop visits owners with unpublished work and excludes refused owners before limiting flush candidates | `TestRefreshSelectsOnlyInflightOwners` |
| A conversation purge keeps retryable SQL references until storage is gone, preserves other owners, and fences replayed captures | `TestPurgeKeepsRowsUntilObjectsAreGoneAndFencesReplay` |
| Account deletion queues an owner prefix purge even if no session was committed | `TestDeletingNoticeQueuesOwnerWithoutSessionRows` |
| Staging cleanup checks the exact chunk prefix and object generation | `TestStagingRemovesOnlyExactVersionInChunkPrefix` in batchobjects |
