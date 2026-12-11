# Entitlement store

| Rule | Test |
| --- | --- |
| The plan adapter reads the stored row and never creates or migrates it. Corrupt rows return an error. | `TestStoredPlanAndNoWrites` |
| A deletion marker or an unavailable read refuses the plan. | `TestFencedAndFailedPlan` |
| LLM usage includes the exact cutoff and later non-date keys. Lifetime cost only sums the primary desktop chat bucket. Local usage falls back to the stored zone. | `TestSliceOneRoutesOnFirestore` |
