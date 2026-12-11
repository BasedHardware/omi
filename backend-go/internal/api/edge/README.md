# edge: the reference API unit

Sixteen small routes from seven Python routers: health, the static map proxy, metrics, eight
retired client contracts, the two proactivity stubs, client flags and trends. It writes no
tenant data. Copy this package's shape when you port a unit. Design, Python citations, the
crash and race table and the departures: [`docs/ports/edge/DESIGN.md`](../../../docs/ports/edge/DESIGN.md).

## Shape

| File | Holds |
| --- | --- |
| `unit.go` | `Unit(p Ports) apix.Unit`: the routes and the reasons. Building it does no I/O |
| `routes.go` | One `apix.Route` per Python route, each with its full `Policy` |
| `ports.go` | What the unit needs from outside. Every method that leaves the process takes `apix.Call` |
| `handlers.go`, `staticmap.go` | Per route: a `decode` that validates, a handler that calls rules and ports, nothing else |
| `wire.go` | Unexported JSON structs and the `encode` functions. Domain types have no JSON tags |
| `reasons.go` | The closed set of reasons, and `Reasons()` |
| `hash.go` | The three uses of `crypto`, which a rules package may not import |
| `rules/` | Every decision as a pure function, tested as tables and against Python-generated vectors |

The adapter is [`internal/adapters/edgestore`](../../adapters/edgestore/README.md); the mount file is
`cmd/apid/mount_edge.go`.

## How the tests run

`rules/testdata/*.json` is written by `rules/testdata/gen_vectors.py`, which executes the Python
functions this unit ports (and FastAPI itself for validation) and records what they return. No
expected value there is typed by hand. The package tests call each route's `Handle` as
`apix.Typed` built it, with in-test ports. The shell (authentication, the deletion gate, the
rate limit) is `apix`'s; when `apitest.Handler` serves, the same cases run through it.

## Rules and the test for each

Routes and policy:

| Rule | Test |
| --- | --- |
| The unit mounts exactly Python's sixteen method-and-path pairs, under its directory name | `TestRoutesAreThePythonRoutes` |
| Every route states a full policy; a route with a tenant enforces the deletion gate | `TestEveryRouteStatesAFullPolicy` |
| Only the outcome route reads a request body; every other route declares none | `TestOnlyTheOutcomeRouteReadsABody` |
| The retired contracts and the proactivity stubs are marked deprecated | `TestRetiredAndStubRoutesAreMarkedDeprecated` |
| Each reason is listed once and none shadows a shell reason | `TestReasonsAreListedOnceAndNoneIsTheShells` |

Health, retired contracts, proactivity stubs:

| Rule | Test |
| --- | --- |
| Health answers `{"status":"ok"}` on GET and HEAD | `TestHealthAnswersOKOnGetAndHead` |
| Each retired contract answers 410 `{"detail":{"error":"feature_retired"}}` with `Cache-Control: no-store` | `TestEveryRetiredContractAnswers410FeatureRetiredNoStore` |
| A retired POST route never reads its body | `TestRetiredPostRoutesAnswer410WhateverTheBody` |
| A retired route still refuses a declared query parameter that is not an integer | `TestRetiredContractsStillValidateTheirDeclaredQueryParameters` |
| The feed is disabled and empty and carries the server's time | `TestFeedIsDisabledAndEmptyWithTheServerTime`, `TestPyISOTimeFormatsAsPythonIsoformat` |
| The feed validates `limit` and `cursor`, reporting both at once | `TestFeedValidatesLimitAndCursor` |
| An outcome is acknowledged and nothing is recorded | `TestOutcomeIsAcknowledgedAndNothingIsRecorded` |
| An outcome body is validated as FastAPI validates it | `TestOutcomeRefusesAnInvalidBodyAsFastAPIDoes`, `TestOutcomeBodyValidationMatchesFastAPIOnEveryVector`, `TestIsUUIDAcceptsTheFourFormsPydanticAccepts` |
| Query parameters are validated as FastAPI validates them | `TestQueryValidationMatchesFastAPIOnEveryVector`, `TestQueryIntRules`, `TestLiteralErrorNamesTheAllowedValues` |

Flags:

| Rule | Test |
| --- | --- |
| The response lists the surface's flags in key order with the store version | `TestFlagsListsTheSurfacesFlagsInKeyOrder`, `TestResolveSurfaceMatchesPythonOnEveryVector` |
| A rule is evaluated: platform limit, active, deny list, allow list, rollout bucket | `TestEvaluateRules` |
| The rollout bucket is PostHog's SHA-1 formula, so imported cohorts do not move | `TestRolloutBucketMatchesPostHogHash`, `TestRolloutBucketAndMapCacheKeyMatchPython` |
| A stored document is coerced as Python coerces it; an unreadable one fails the refresh | `TestRuleFromDocCoercesAsPythonDoes`, `TestRuleFromDocRules` |
| A rule with unusable platforms is served disabled on its surfaces | `TestDisabledRuleKeepsOnlyItsSurfaces` |
| The upload hold is off on iOS below the configured build; platform and build come from headers | `TestBuildAtLeastRules`, `TestFlagsReadsThePlatformAndBuildHeaders` |
| With no store, nothing read yet, or a snapshot unconfirmed for over ten minutes, the answer is a null version and no flags, each with its reason | `TestFlagsAnswersNullVersionAndNoFlagsWhenTheSnapshotMayNotBeServed`, `TestServeSnapshotRules` |
| The snapshot is refreshed on Python's two cadences | `TestRefreshCadenceRules` |
| A missing or unknown surface is a 422 | `TestFlagsRefusesAMissingOrUnknownSurface` |

Static map:

| Rule | Test |
| --- | --- |
| Pins are parsed, bounded, quantized, de-duplicated and sorted as Python does; the cache key text is byte for byte Python's | `TestParsePinsMatchesPythonOnEveryVector`, `TestParsePinsRules`, `TestParsePinsStopsReadingAtFiftyPins`, `TestPyFloatReprMatchesPython` |
| An oversized request is scaled to the provider's limit and shares a cache entry | `TestEffectiveDimensionsMatchesPython`, `TestEffectiveDimensionsKeepsTheAspectRatioUnderTheProviderLimit`, `TestStaticMapScalesAnOversizedRequestToTheProviderLimitAndSharesItsCacheEntry` |
| The frame, the pin positions and the provider query are Python's | `TestFramePinsMatchesPythonOnEveryVector`, `TestFramePinsRules`, `TestThemesAreTheTwoTheRouteAccepts` |
| A cached render is served without the lock or the provider | `TestStaticMapServesACachedRenderWithoutTheLockOrTheProvider` |
| A miss renders once, caches the result and releases the lock; a repeat is a cache hit (one paid call) | `TestStaticMapRendersOnceCachesTheResultAndReleasesTheLock` |
| The lock holder re-reads the cache before it pays | `TestStaticMapRechecksTheCacheAfterTakingTheLock` |
| A request that finds the lock held waits for the holder's render | `TestStaticMapWaitsForTheLockHolderAndServesItsRender` |
| A holder that never finishes costs a waiter 15 s, then it renders itself | `TestStaticMapRendersItselfWhenTheHolderNeverFinishes` |
| A lock store that is down neither delays nor fails the request | `TestStaticMapRendersAtOnceWhenTheLockStoreIsDown` |
| Every render failure is the same 502 with its own reason, and is never cached | `TestStaticMapRenderFailuresAre502WithTheirReasonAndAreNeverCached` |
| Pins too spread out for the size are refused before the cache is asked | `TestStaticMapRefusesPinsThatDoNotFitBeforeAskingTheCache` |
| Malformed pins are a 400; every invalid parameter is reported in one 422 | `TestStaticMapRefusesMalformedPinsWith400`, `TestStaticMapReportsEveryInvalidParameterAtOnce` |

Trends and metrics:

| Rule | Test |
| --- | --- |
| Only the five known categories with a usable id are returned | `TestKeepCategoryRules` |
| Topics are ordered by mentions, stored order among equals; topics outside the fixed list are dropped | `TestShapeTopicsOrdersByMentionsAndDropsUnknownTopics`, `TestValidTopicIsExactlyPythonsValidItems` |
| The response is a closed shape; absent optional fields are omitted | `TestTrendsListsKnownCategoriesWithTheirTopicsMostMentionedFirst` |
| A store failure is a 500, never a shorter list | `TestTrendsStoreFailureIs500NotAShorterList` |
| `/metrics` accepts only the configured bearer secret, compared in constant time; no secret refuses everything | `TestMetricsVerifierAcceptsOnlyTheConfiguredBearerSecret` |
| `/metrics` serves the exposition as text; an unreadable registry is a 500 with its reason | `TestMetricsServesTheExpositionAsText` |

## Waiting on shared code

Each is a request file under [`docs/ports/edge/requests/`](../../../docs/ports/edge/requests/);
the table at the end of `DESIGN.md` says what the unit does until each is answered.

- `apix.Output` has no reason and no raw body, so a degraded 200 is counted as `ok` and the
  PNG goes through `Output.Stream`: `apix-output-reason.md`, `apix-raw-body.md`.
- `apix.Input.Header` returns one value. Python ignores `X-App-Platform` and `X-App-Build` when
  either is sent twice: `apix-header-values.md`.
- The builder has no flag database and no metrics registry, and `docstore` cannot read
  `trends/{id}/topics`: `apid-flag-store.md`, `apid-metrics-registry.md`,
  `docstore-global-reads.md`.
- `apix.Server.Mount` and `apitest.Handler` are not built, so no test here runs a request
  through the shell, and the parity corpus is unrecorded (`docs/ports/edge/ORACLE.md`).
