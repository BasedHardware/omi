# Payment store

| Contract | Verification |
| --- | --- |
| Tenant reads use one read-only transaction with the deletion marker. A miss never provisions a row. | `TestMissingAndDeletingOwnersAreNeverProvisioned` |
| First-week state and offer windows remain untouched for unset, true and false flag settings. | `TestFirstWeekFlagDoesNotChangeReadsOrRewriteBillingState` |
| Monthly overage uses the stored plan and current UTC-month chat counters, including legacy counters. | `TestOverageReadsOnlyCurrentMonthAndPreservesLegacyCounters` |
| Expanded prices can use a shared Redis cache hit. A miss reads Stripe without filling Redis. | `TestAvailablePlansLocalizesFromSharedReadOnlyPriceCache` |
| Stripe's preview is the sole provider POST. It calculates an ephemeral quote. | `TestYearlyPreviewAndRetentionUseOnlyProviderReads` |
| Experiment enrollment preserves the existing cohort hash. | `TestYearlyFlagArmUsesPersistedCohortHash` |
