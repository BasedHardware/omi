# Postgres session log

| Rule | Test |
| --- | --- |
| Concurrent retries share one chunk. Tenant scopes cannot read or write each other's chunks. | `TestAdmitIdempotentAndOwnerScoped` |
| VAD silence records a receipt without a session or work for compute. | `TestSilentIntakeRecordsWithoutCreatingSession` |
| One SQL grant authorizes paid compute. Expiry cannot grant again. Settlement accounts for a chunk once. | `TestPackedClaimAndOnePaidGrantAfterLostResponse` |
| An upload poll reads its tenant's chunk states and original file count. | `TestSilentUploadStatusIsTerminalAndTenantScoped` |
| Out-of-order completions publish in capture order. Idle summary runs once. A deleted conversation stays absent. | `TestSessionPublicationAndSummaryOnPostgresAndFirestore` in workerd |
