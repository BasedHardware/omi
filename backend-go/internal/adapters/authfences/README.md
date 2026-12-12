# BYOK enrolment fence

| Rule | Test |
| --- | --- |
| Provider names and HTTP header names match Python’s BYOK_HEADERS. | `TestProviderHeadersMatchPython` |
| Absent or empty headers skip the store. Validation reads only the authenticated tenant's enrolment. | `TestEmulatorBYOKHeadersAndRecovery`, `TestEmulatorGateFenceLimiterOrderingAndAuthClass` |
| An active enrolment needs a timestamp within the inclusive seven-day window. Missing, inactive or malformed enrolment grants no provider keys. | `TestDecideEnrolment`, `TestEmulatorBYOKStateShapes` |
| Every enrolled provider must match. The first refusal follows sorted provider order. Only enrolled names reach the handler. | `TestDecideEnrolment`, `TestEmulatorBYOKHeadersAndRecovery` |
| Recovery paths remain reachable after a failed check and publish only successfully validated enrolments. | `TestRecoveryModeMounting`, `TestRecoveryPathsMatchPython`, `TestEmulatorBYOKHeadersAndRecovery` |
| Fingerprints accept the current and legacy forms and hash Latin-1 header bytes as Python does. | `TestFingerprintMatchesPython` |
| Cache hits reuse enrolment state. Misses share one read per tenant. A timeout grants no keys and is retried by the next request. Invalidation detaches any pending read. | `TestEmulatorCacheExpiryAndInvalidation`, `TestEmulatorConcurrentMissesCoalesce`, `TestEmulatorReadTimeoutClearsAndRetries`, `TestEmulatorInvalidationDetachesAnOlderRead` |
| The bounded cache evicts the least recently used enrolment. | `TestBYOKCacheEvictsLeastRecentlyUsed` |
| A deletion marker that appears after admission prevents a cache miss from returning keys. | `TestEmulatorDeletionAfterGateWithholdsKeys` |
| The deletion gate runs first. A refusal spends no rate slot. Developer-key principals skip the fence. | `TestEmulatorGateFenceLimiterOrderingAndAuthClass` |
