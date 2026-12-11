# Desktop

Slice 1a serves the seven public desktop routes from the
[desktop-proxy design](../../../docs/ports/desktop-proxy/DESIGN.md).
The unit has a single Redis PING port and includes no tenant storage.

| Rule | Test |
| --- | --- |
| Health provenance, readiness statuses, domain-association bytes and permanent VM tombstones match the draft vectors | `TestDraftParityFixtures` |
| The root is exact and the public routes bypass tenant admission | `TestRootDoesNotCatchOtherPaths`, `TestPublicPolicyAssertion`, `TestPublicRoutesWithRedisAndFirestoreFences` |
| Presence of a company LLM credential refuses startup | `TestCredentialPresenceRefusesStartup` |
| An unknown probe result fails closed | `TestUnknownReadinessObservationFailsClosed` |
