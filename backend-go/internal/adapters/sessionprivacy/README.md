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
| A lost reply during a live move keeps both deletion identities until SQL acknowledges the move. A purge of the original retries placeholder cleanup. | `TestSessionClosesDuringRecognition` in workerd |
| The extra standalone identity applies only to external live sessions awaiting first publication | `TestStandalonePurgeOnlyAliasesUnacknowledgedExternalMove` |
| Startup refuses the old replay or deletion function after a downgrade | `TestPublicationRebindMigrationRollback` |

## Deletion during first publication

An external upload can bind to a recording that closes during recognition.
If its capture extends beyond the closed recording, Firestore moves the
unpublished binding into a standalone placeholder. A lost reply leaves SQL
pointing at the recording. Until recovery commits, a purge of either the
recording ID or the session ID must fence publication and remove the staged
objects, chunks and session. The explicit admission target stays unchanged.
An empty target still selects device uploads by capture gap.

Recovery rechecks both IDs under the shared owner lock. If the original is
purged first, cleanup uses the session binding and the same edit checks as
empty recognition. An untouched placeholder is retired. A missing or
detached one needs no further work. A failed cleanup leaves the purge pending.
After SQL acknowledges the move, the standalone ID owns the session.

## Release and rollback

Keep external Go intake off. Migration `008_publication_rebind.sql` replaces
the replay and inferred deletion functions. It requires `deploy-approved`
and the full `workerd migrate` path. The additive installer does not apply it.
Run the updated migration before starting the new workers or upload API.
Older migrators can reinstall 004 and 007. The new privacy readiness check
rejects either downgrade.

Before rolling back, stop new moves and drain pending purges and all live
external sessions with `flushed=0 AND first_flush_started_at IS NOT NULL`
using the new worker. Include tombstones. Do not mix old purge workers with
in-flight moves. A downgrade cannot repair an already finished purge.

This change does not repair historical rows. A named external upload retains
its original admission target, so later native Record admission can still
return HTTP 422 (`bind_kind`). A distinct chunk added after first publication
can still extend the native finish past the audio end for named or device
matches. Both cases remain release blockers.
