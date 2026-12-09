# Postgres session log

| Rule | Test |
| --- | --- |
| Concurrent retries share one chunk. Tenant scopes cannot read or write each other's chunks. | `TestAdmitIdempotentAndOwnerScoped` |
| VAD silence records a receipt without a session or work for compute. | `TestSilentIntakeRecordsWithoutCreatingSession` |
| One SQL grant authorizes paid compute. Expiry cannot grant again. Settlement accounts for a chunk once. | `TestPackedClaimAndOnePaidGrantAfterLostResponse` |
| An expired paid reservation reaches terminal failure and counts as one paid call. | `TestExpireAuthorizedSettlesPaidFailureOnce` |
| A refused owner cannot admit or compute, and previously issued reservations are revoked. | `TestDeletionGraceStopsAdmissionAndComputeAndRevokesReservations` and `TestWorkerPurgesRefusedStaging` in workerd |
| Admission requests with the same chunk manifest append to one receipt. | `TestSessionAdmissionAppendsToOneHandleAcrossRequests` in workerd |
| An upload poll reads its tenant's chunk states and original file count. | `TestSilentUploadStatusIsTerminalAndTenantScoped` |
| Out-of-order completions publish in capture order. Idle summary runs once. A deleted conversation stays absent. | `TestSessionPublicationAndSummaryOnPostgresAndFirestore` in workerd |
| A BYOK-funded chunk (metadata `funding: byok`) is not held by platform entitlement and is not metered in `owner_usage`; a platform chunk in the same session keeps both. | `TestBYOKChunksBypassEntitlementHoldAndMetering` |
| BYOK vendor settlements and expired BYOK grants keep their paid mark but add no owner usage. | `TestBYOKVendorAndExpiredGrantsAreNotMetered` |
