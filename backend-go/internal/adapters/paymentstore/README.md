# Payment store

| Contract | Verification |
| --- | --- |
| Tenant reads use one read-only transaction with the deletion marker. A miss never provisions a row. | `TestMissingAndDeletingOwnersAreNeverProvisioned` |
| First-week state and offer windows remain untouched for unset, true and false flag settings. | `TestFirstWeekFlagDoesNotChangeReadsOrRewriteBillingState` |
| Monthly overage uses the stored plan and current UTC-month chat counters, including legacy counters. | `TestOverageReadsOnlyCurrentMonthAndPreservesLegacyCounters` |
| Expanded prices can use a shared Redis cache hit. A miss reads Stripe without filling Redis. | `TestAvailablePlansLocalizesFromSharedReadOnlyPriceCache` |
| Stripe's preview is the sole provider POST. It calculates an ephemeral quote. | `TestYearlyPreviewAndRetentionUseOnlyProviderReads` |
| Experiment enrollment preserves the existing cohort hash. | `TestYearlyFlagArmUsesPersistedCohortHash` |
| Connect only selects a default when none is set. The deletion marker blocks a delivery both at admission and inside the transaction. | `TestPythonConnect` |

From `backend/`, run
`../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python ../backend-go/cmd/apidreplay/testdata/payment-connect/connect.py`.
This signs synthetic deliveries for the Python Stripe SDK under the parity
network guard. The duplicate and late cases start with the document returned
by the first delivery. The test exercises the isolated Connect unit only.
It uses no billing API. No deployment or production allowlist changes are needed for replay.
