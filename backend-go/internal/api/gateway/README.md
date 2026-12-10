# gateway

The LLM gateway's HTTP unit: the Go draft of `backend/llm_gateway`. It authenticates internal
services, asks the policy plane what to call, calls the provider through a port, keeps keyed
chat operations idempotent and records every provider attempt in the ledger. It does no I/O
itself. Design, departures and what is not ported: `docs/ports/gateway/DESIGN.md`.

| Route | Handler |
| --- | --- |
| `GET /health` | open liveness |
| `GET /ready` | configuration summary, 503 when a managed provider has no key |
| `POST /v1/embeddings` | one embeddings call on the lane's primary provider |
| `POST /v1/chat/completions` | one non-streaming chat completion with retry, fallback and last-known-good |
| `POST /v1/chat/completions/operations` | the same under an idempotency key: one paid dispatch per key |
| `GET /v1/chat/completions/operations/{key}` | the stored completion of a key |

Not served yet (refused, never silently degraded): streaming, the proactivity budget, the
Anthropic messages surface, notes v2, images, systemone, Vertex.

## Rules and the tests that enforce them

Pure rules (`rules/`) are checked against vectors recorded from the Python functions
(`rules/testdata/python_vectors.json`, written by
`backend/testing/go_port_vectors/gateway_http/gen_rule_vectors.py`).

| Rule | Test |
| --- | --- |
| Every route declares a full policy; only `/health` is open; no credential header is listed | `TestEveryReasonIsListedOnceAndEveryRouteDeclaresItsPolicy` |
| Service authentication: constant-time token, allow-listed caller, the asserted user is the tenant; a uid that can not name a document is refused at the boundary | `TestServiceAuthenticationNamesTheAssertedUserAsTenant`, `TestHealthIsOpenAndEveryOtherRouteNeedsServiceAuthentication` |
| Canonical request bytes, response bytes, scope ids, error bodies, request ids, backoff, SSE framing, usage receipts and service auth equal Python's | `TestCanonicalRequestBytesEqualPythonForEveryVector`, `TestResponseBodyBytesEqualStarletteForEveryVector`, `TestScopeDocumentEqualsPythonAndUnusableOwnersAreRefused`, `TestProviderStatusMapsToTheSameClassAndErrorBodyAsPython`, `TestRequestIDIsAcceptedOnlyAsACanonicalUUIDInEitherCase`, `TestBackoffEqualsPythonForEveryVector`, `TestSSEDecoderYieldsTheSameEventsPerChunkAsPython`, `TestChatUsageNormalisesTheSameCountsAsPython`, `TestServiceAuthAdmitsAndRefusesTheSameRequestsAsPython` |
| Claim states: what a second request means (replay, conflict, pending, held, expired) | `TestReadClaim` |
| Settlement: only the holder commits; no result or an oversized one holds the claim | `TestSettle` |
| What may be keyed: one canonical key, an owner, a known environment, no proactivity, a non-streaming object under one mebibyte | `TestAdmitKeyed`, `TestKeyedBody` |
| Every protocol code has its status, Retry-After and body | `TestKeyedStatusAndBodyForEveryCode` |
| The ledger document has Python's field names, defaults and attribution | `TestEventFieldNamesAndDefaultsEqualPythons`, `TestEventCarriesThePythonLedgerFields`, `TestEventAttribution`, `TestRollup` |
| A managed 429 waits its backoff before the retry; every attempt is priced and recorded | `TestAManaged429IsRetriedAfterItsBackoffAndEveryAttemptIsPriced`, `TestARetriedProviderFailureRecordsEveryAttempt` |
| A request past its deadline calls no provider | `TestARequestPastItsDeadlineCallsNoProvider` |
| Fallback inside a route and to the last-known-good route happen only for the listed failure classes | `TestTheLastKnownGoodRouteAnswersOnlyTheFailuresItIsListedFor`, `TestAFailedProviderIsAnsweredByTheNextOneAndBothAreRecorded` |
| A BYOK request spends only the forwarded key and is never answered with a company key | `TestAForwardedKeyIsNeverReplacedByACompanyKey`, `TestAForwardedKeyIsTheOnlyKeySpentAndItsCostIsNotOmis` |
| A prompt cache key is bound to its owner and tenant; an ownerless request has none | `TestAPromptCacheKeyIsBoundToItsOwner` |
| Provider text never reaches a response | `TestAProviderRefusalReachesTheCallerAsAClassNeverAsProviderText` |
| A refused request reaches no provider and writes no ledger record | `TestRequestsTheGatewayRefusesNeverReachAProvider` |
| An unexpected fault is an error for the shell (500, reason unknown), and the paid attempt behind it is still recorded | `TestAnUnexpectedFaultIsAnErrorForTheShellNotAnInventedAnswer` |
| The accounting switch and an attempt with no owner are counted, not written | `TestTheLedgerSwitchAndAnUnownedAttemptAreCountedNotWritten`, `TestAnUnattributedRequestIsServedAndItsLedgerGapIsCounted` |
| One key is dispatched once; a second request gets the stored bytes; the result has exactly one ledger record | `TestAKeyedRequestIsDispatchedOnceAndReplayedByteForByte`, `TestConcurrentRequestsWithOneKeyDispatchOnce` |
| A key whose outcome is unknown is held and never dispatched again | `TestAKeyedRequestWhoseOutcomeIsUnknownIsHeldAndNeverDispatchedAgain` |
| Nothing is claimed or recorded for an account being deleted | `TestNothingIsRecordedOrClaimedForAnAccountBeingDeleted` |
| The workers' existing Go client works against this gateway unchanged | `TestTheExistingGoClientCompletesReplaysAndRecoversAgainstThisGateway` |

## Ports

`Resolver` (policy plane, pure), `Providers`, `Operations` (keyed claims and results),
`Ledger`, `Entropy`, `Observer`. `gatewaytest` is a table-driven `Resolver` for tests only.

Not tested: an attempt cut short by the caller going away (the test call can not be ended
mid-request until the shell exists).
