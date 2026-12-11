# Entitlements

| Rule | Test |
| --- | --- |
| Slice 1 mounts six Firebase-authenticated GETs. The LLM summary includes five ranked features, and the dedicated ranking defaults to three. | `TestSliceOneRoutesOnFirestore` |
| Equal token totals keep first-seen order. | `TestTopFeaturesKeepsFirstSeenOrderOnTies` |
| Plan identity and validity follow the stored billing row. | `TestValidPlan`, `TestRenewalProjectionAndProAlias` |
| The referral grant respects its window and paid coverage. | `TestReferralWindowAndCoverage` |
| The static trial and phone allocations follow the Python catalog. | `TestCatalogDrift` |
