# Payments

| Contract | Verification |
| --- | --- |
| Six authenticated GETs and one public capture GET. No checkout or billing write handlers. | `TestTenantRoutesRequireAuthAndMutationRoutesAreAbsent` |
| All seven policies reflect Python provisioning or activity writes. | `TestPythonEffectsExcludeAllSevenGETsFromReadOnlyMount` |
| Referral links match Python's HMAC and redirect/cookie contract. | `TestReferralWireContract` |
| Invalid yearly query values retain the FastAPI error envelope. | `TestYearlyQueryReturnsFastAPIValidation` |
| Catalog currency approval, paid-through access, offers and monthly overage are exercised through the shell. | `paymentstore` emulator tests and `parity/corpus/payments` |
