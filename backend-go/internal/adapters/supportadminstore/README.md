# Support admin adapters

| Rule | Test |
| --- | --- |
| Custody comes from the pinned plane when the owner lives on another plane. | `TestTargetCustodyUsesPinnedPlane` |
| Both audit collections stay pinned and omit the request and email digests. | `TestAuditRecordsOnPinnedPlane` |
| Case owner resolution, fair-use evidence and report date queries read their mapped stores. | `TestOwnerAndAggregateQueriesOnEmulator` |
| Roles expire on read and chunk diagnostics preserve the bounded cursor and retention rules. | `TestRolesAndChunkPageOnEmulator` |
| Private bundle retrieval checks the index again, binds the object to the fenced owner and enforces the byte limit. | `TestDiagnosticsTicketBindsOwnerAndBoundsObject` |
| Redis counters match the live speech windows, UTC budget and cache invalidation. | `TestEnforcementMetersOnRedis` |
| The operator only sees a response after audit start, owner resolution, target fence and audit finish. | `TestStoredOwnersAreFencedBeforeContent`, `TestAuditFailuresAndUnresolvedOwners` |
| Admin and support authentication refuse malformed or stale credentials and role loss. | `TestOperatorRefusals`, `TestSupportRoleCheckedPerRequest` |
| The HTTP shell exposes the Slice 1 inventory and the case-status limit. | `TestSliceOneRouteInventoryAndProjections`, `TestPublicCaseIPLimitAndOutage`, `TestChunkUIDBoundsAndTicket` |
| All staged routes can persist changes and must fail read-only admission. | `TestEveryRouteHasWriteEffects`, `TestMountReadOnlyRejectsAllSupportRoutes` |
| Fair-use expiry checks the deletion marker and respects a concurrent quiet-period renewal. | `TestExpiryRefusesDeletionAndStaleRead` |
| Expiry persists before the cached stage is removed. | `TestStatusExpiryAndRedisOnEmulators` |
