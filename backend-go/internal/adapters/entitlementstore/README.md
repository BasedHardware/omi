# Entitlement store

| Rule | Test |
| --- | --- |
| The plan adapter reads the stored row and never creates or migrates it. Corrupt rows return an error. | `TestStoredPlanAndNoWrites` |
| A deletion marker or an unavailable read refuses the plan. | `TestFencedAndFailedPlan` |
| LLM usage includes the exact cutoff and later non-date keys. Lifetime cost only sums the primary desktop chat bucket. Local usage falls back to the stored zone. | `TestSliceOneRoutesOnFirestore` |
| Prepaid periods include their final instant. Backer and other promo grants expire exclusively. Audio admission and the phone profile use the same account snapshot rules. | `TestPythonAccountPlans` |

From `backend/`, run
`../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python ../backend-go/internal/adapters/entitlementstore/testdata/record.py`.
The recorder calls Python's non-provisioning subscription reader and phone profile
lookup. It checks the account version before and after each read. Provisioning,
migration and the subscription cache are outside this comparison.
