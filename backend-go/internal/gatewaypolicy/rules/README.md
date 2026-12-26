# gatewaypolicy/rules

The LLM gateway's policy decisions as pure functions over values. Standard library only; no
clock, environment, file or network. The caller gathers the facts, calls a rule and performs
what it decided. The vector tests that compare these rules with Python live one directory up
(`../README.md`), because this package may not import the loader that reads the vectors.

| File | Decides |
| --- | --- |
| `types.go`, `config.go`, `dyn.go` | the closed sets, the configuration values, and how a decoded JSON value is read the way Python reads it |
| `config_validate.go` | which configurations may be served with |
| `resolve.go` | lane and routes for a request, the serving route, Dream's capacity pin, credential admission |
| `validate.go`, `validate_shapes.go` | chat, embeddings and decision-model request validation |
| `fallback.go` | what follows a failed attempt, attempt limits, failure-to-rejection mapping |
| `budget.go`, `flex.go` | output cap, 429 backoff, Flex admission and time split, what follows a failed Flex attempt, proactivity worst case |
| `cost.go`, `usage.go` | rate-card selection, cost estimate, provider usage normalisation |
| `cache.go`, `pyjson.go` | cache policy, cache keys, canary bucket, and the `json.dumps` byte form they hash |
| `ptpolicy.go` | reserved (Vertex Provisioned Throughput) capacity: states, action, plan, guard, failure classification |

Rules that no vector reaches, or that Go decides differently on purpose:

| Rule | Test |
| --- | --- |
| The failure classes are a closed set: every constant is listed once, and an unknown name is refused. | `TestFailureClassesListsEveryConstant`, `TestParseFailureClassRefusesUnknown`, `TestClosedSetsRefuseUnknownNames` |
| Once any output has reached the caller, no failure of any class moves the request to another provider or route. | `TestNoFallbackAfterOutput` |
| Before output: next provider, then the last-known-good route; a stream never changes route; a capped request, a Dream request and a failure on the last-known-good route stop. | `TestNextStep`, `TestCappedStreamReportsItsOwnFailure` |
| The last-known-good route is offered only when it is a different artifact. | `TestSelectLKGNeedsADifferentArtifact` |
| A route cannot opt a request, configuration or caller-key failure into crossing routes; `never_fallback_on` wins over `fallback_on`. | `TestRouteCannotOptIntoCrossingForNeverClasses`, `TestNeverListWinsOverFallbackList` |
| A provider-rejected request moves to Luna only from an Omi-paid, reserved-capacity Gemini primary whose only fallback is Luna, with both policies allowing it. | `TestLunaExceptionNeedsEveryCondition` |
| Attempts per provider: the route's limit, one for Dream, never more than a cap leaves. | `TestMaxAttempts`, `TestAttemptCap` |
| A success counts as a fallback across routes always, and within a route only on a different provider or model. | `TestActualFallback` |
| A request's time: the route's timeout, lowered by a background budget of at most 110 s; scoped Flex gets what is left after the lane's Standard reserve. | `TestPlanBudget` |
| After a failed Flex attempt the Standard attempt is made only when Flex is known not to have been billed: a timeout always ends the request, and inside a Flex window so does anything but a 429 with no usage. A 429 is retried on Flex once when the backoff fits the window. | `TestAfterFlexFailure`, `TestFlexWindowAllows` |
| The 429 pause doubles from two seconds, honours Retry-After, and never exceeds 60 s or the remaining budget. | `TestBackoff429` |
| Rules return new values and leave the caller's maps alone. | `TestApplyOutputBudgetDoesNotChangeItsInput`, `TestValidateChatLeavesTheBodyUnchanged`, `TestSplitPrefix`, `TestScopeCacheKey` |
| A budgeted attempt that cannot be priced is refused, never reserved at zero. | `TestProactivityWorstCase` |
| Cost: the card in effect on the UTC day, the long-context tier, Flex at half price, negative savings for an unrepaid cache write; unknown models and unreported usage are unpriced, never zero. | `TestEstimateCost`, `TestRoundMicroUSDRoundsHalfAwayFromZero` |
| Usage that could overflow the arithmetic is unpriced (`usage_out_of_range`), and huge reported counts are held at a bound. | `TestEstimateRefusesOutOfRangeUsage`, `TestUsageNormalisationBoundsHugeCounts` |
| The configuration checks, one refusal per rule. | `TestFixtureConfigIsValid`, `TestValidateConfigRefuses` |
| Resolution, serving and credential admission in words. | `TestResolveChat`, `TestSelectServing`, `TestCheckCredentials` |
| The cache plan: explicit marks a long prefix and derives the key from the marked prefix and tools; off strips; a caller's own choice is kept; the outline switch turns explicit into implicit. | `TestPlanCache`, `TestPlanCacheKeyMaterial`, `TestOutlineSwitchTurnsExplicitIntoImplicit` |
| The canary bucket hashes the route id and messages in Python's compact form; a digest that is not hexadecimal lands outside every partial canary. | `TestCanaryBucket` |
| `EncodeJSON` writes the bytes `json.dumps` writes: sorted keys, both separator styles, ASCII escapes with surrogate pairs, integers as written, floats as `repr`. | `TestEncodeJSONMatchesPython`, `TestEstimatedPrefixTokensCountsCharactersNotBytes` |
| The attempt plan in words; only a dedicated success served from provisioned throughput proves an order active; the retiring model served on demand is refused. | `TestAttemptPlan`, `TestObserveAttempt`, `TestRejectsOnDemand` |
