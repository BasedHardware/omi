# apix: the one HTTP shell

Every ported API unit mounts on this package. A unit builds an `apix.Unit` (routes, each with
a full `Policy`, and its reasons); `Server.Mount` validates it and serves each route through
one fixed pipeline. A unit never imports `net/http`.

Go tests replay the [recorded Python vectors](testdata/python_vectors.json).

## The pipeline

Every request runs the same steps, in this order, and a route cannot rearrange them:

1. CORS. A preflight is answered here and reaches no route.
2. Route and method match: Starlette's 404 and 405.
3. Clock-skew refusal (408), then the deadline is armed from `Policy.Timeout`.
4. The body is read, at most `Policy.MaxBodyBytes` (413 beyond).
   Set `Policy.JSONBody` for FastAPI body models. A nonempty body with absent
   Content-Type, application/json or application/*+json gets a syntax check here.
   This preserves FastAPI 0.121.0 behavior. FastAPI 0.135.4 only parses JSON for
   application/json or application/*+json. Without Content-Type, Python passes
   raw bytes through dependency resolution and a JSON object model rejects them
   with 422. Go still checks headerless JSON syntax before authentication and
   can pass valid headerless JSON to a handler. With a JSON media type, both
   reject malformed JSON with 422 before authentication.
   Dependency resolution calls `get_current_user_uid` and its deletion check
   before `request_body_to_args`, so missing bodies and schema errors stay in
   the handler. Raw and signed body routes retain their declared admission order.
5. Authentication tries `Policy.Auth` in order and accepts the first success. Only
   `Route.Verify` for `AuthSignedToken` receives the bounded body bytes.
6. The account-deletion gate, for a request with a tenant on a `GateEnforced` route.
7. The rate limit, `Policy.RateLimit`.
8. The handler, with a `Call`.
9. Error mapping, one counter increment and one log line. With `Config.QuietSuccess` the line
   is written only for a status of 400 or above, a panic or an undeclared reason.

## What a unit writes

```go
func Unit(p Ports) apix.Unit {
    return apix.Unit{
        Name:    "action-items",
        Reasons: Reasons(),
        Routes: []apix.Route{{
            Method: "GET", Pattern: "/v1/action-items/{action_item_id}",
            Policy: apix.Policy{
                Auth:         []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
                Deletion:     apix.GateEnforced,
                RateLimit:    apix.NoRateLimit(),
                Timeout:      apix.TimeoutDefault,
                MaxBodyBytes: apix.BodyNone,
                Surface:      apix.SurfaceFirstPartyApp,
                DataDomain:   apix.DomainActionItems,
            },
            Handle: apix.Typed(decodeGet, p.get, encodeItem),
        }},
    }
}
```

Go deliberately skips the own-key check (`Policy.BYOK`, `internal/adapters/authfences`) on
routes that start no AI work. Any Go route that does must have the check or refuse own-key
users. `/v1/users/processing-backlog/process` needs one of the two before it goes on any
rollout list.

- `decode func(apix.Input) (Req, *apix.Error)` is the only place the request is validated.
  Return `apix.Invalid(apix.Issue{...})` for FastAPI's 422 list, `apix.BadJSON(offset)` for a
  body that is not JSON.
- The handler returns `*apix.Error{Status, Reason, Detail}` for every case it knows. Any other
  error is a 500 with reason `unknown`.
- A port that leaves the process takes the `apix.Call`. It is a `docstore.Live`: pass it to
  `Store.Fenced` and `Store.FencedRead`. Use `call.Operation(step)` as the identity of a paid
  or external call.
- In tests, `apitest.CallForTest(t, "uid-test-1")` gives a port a live call, and
  `apitest.Handler(unit, deps)` serves the unit on the real shell. Authenticate a test request
  with `Authorization: Bearer <apitest.TestAdminKey><uid>`.

## Rules and the tests that hold them

"Python" in a rule means the test replays `testdata/python_vectors.json`, recorded from the
real Python functions by `testdata/python_vectors.py`.

| Rule | Test |
| --- | --- |
| `Typed` runs decode, then the handler, then encode; a refused decode never reaches the handler | `TestTypedRunsDecodeThenHandlerThenEncode` |
| `Call.Operation` is the same for one idempotency key, tenant, route and step, and differs when any of them differs; with no key it is per request | `TestCallOperationIsStableForAnIdempotencyKeyAndUniqueWithout`, `TestOperationFollowsTheIdempotencyKey`, `TestOperationMaterial`, `TestOperationMaterialWithoutAKeyIsPerRequest`, `TestOperationMaterialFieldsCannotBleedIntoEachOther` |
| Every closed set lists each value once, every auth class has a principal kind, every timeout class a default | `TestClosedSetsListEveryValueOnce` |
| `New` refuses an unsafe config (no series budget, a short log salt, a wildcard CORS origin, a non-positive timeout) and a missing gate, limiter, clock or logger | `TestNewRefusesAnUnsafeConfig`, `TestNewRefusesAMissingDependency`, `TestValidOriginsRefusesAWildcard` |
| D4: a route with a zero or partial `Policy`, or an auth class with no authenticator, does not mount; every gap is reported at once | `TestD4MountRefusesZeroPolicy`, `TestD4MountRefusesAClassWithNoAuthenticator`, `TestValidateRoute`, `TestValidateRouteReportsEveryGapOfAZeroPolicy` |
| D9: a route with no body bound, or a timeout class with no duration, does not mount; a body over the bound is 413 before the handler; a `BodyNone` route reads nothing | `TestD9MountRefusesZeroBodyBound`, `TestD9MountRefusesATimeoutClassWithNoDuration`, `TestBodyOverTheBoundIs413`, `TestBodyNoneRouteReadsNothing` |
| D3: a unit's reasons are a declared, well-formed set; an unclassified error is 500 `unknown`, counted once; an undeclared reason is served and counted `unknown` | `TestD3MountRefusesUndeclaredReasons`, `TestValidateReasons`, `TestD3InjectedAdapterFaultIsUnknownCountedOnce`, `TestD3UndeclaredReasonIsServedAndCountedUnknown` |
| `Mount` refuses a duplicate method and pattern, patterns the mux cannot tell apart, a unit over the series budget, two limits under one policy name, a bad unit name and an empty unit; and anything once serving | `TestMountRefusesADuplicateMethodAndPattern`, `TestMountRefusesPatternsTheMuxCannotTellApart`, `TestMountRefusesAUnitOverTheSeriesBudget`, `TestMountRefusesTwoLimitsUnderOnePolicyName`, `TestMountRefusesAnInvalidUnitNameAndAnEmptyUnit`, `TestSeriesUnitNameAndSameLimit`, `TestMountAndAddReadinessAreRefusedOnceServing` |
| User authentication answers Python's 401s for every recorded `Authorization` header, and the `<ADMIN_KEY><uid>` form authenticates as that uid, counted `admin_impersonation`, unless turned off | `TestUserAuthMatchesPythonForEveryRecordedHeader`, `TestBearerMatchesPythonForEveryRecordedHeader`, `TestAdminImpersonationIsCountedWithItsOwnReason`, `TestAdminImpersonationCanBeTurnedOff` |
| The admin key is compared in constant time and refused with Python's two details; a missing header is 403 (A5) | `TestAdminKeyMatchesPythonForEveryRecordedCandidate`, `TestAdminRefusedNamesTheHeaderThatWasSent`, `TestA5MissingAdminKeyIs403` |
| Internal OIDC accepts only the configured audience and invoker, with Python's refusals | `TestInternalOIDCMatchesPythonForEveryRecordedCase`, `TestOIDCRefusalsMatchPython` |
| `Route.Verify` receives the bounded body for signed requests. Other authenticators receive no body (A4). User mechanisms must name a tenant. | `TestSignedFormBody`, `TestSignedTokenRouteIsVerifiedByItsOwnRule`, `TestA4AuthenticationReceivesNoBodyAndWritesNothing`, `TestAUserAuthenticatorThatNamesNoTenantIsRefused` |
| The deletion gate answers Python's 403 for every recorded marker, and 503 when the marker cannot be read; the handler does not run | `TestGateMatchesPythonForEveryRecordedMarker`, `TestGateUnreadableMarkerIs503AndTheHandlerDoesNotRun`, `TestGateUnavailableIsPythons503`, `TestGateRules` |
| A `GateOpen` route serves a deleting account; a request with no tenant is not gated; the gate runs before the limiter | `TestGateOpenRouteServesADeletingAccount`, `TestGateDoesNotRunForARequestWithNoTenant`, `TestGateRunsBeforeTheLimiter` |
| `docstore.ErrOwnerDeleting` from an adapter is the gate's response for the marker as re-read; `ErrAccountErased` is 410 | `TestErrOwnerDeletingFromAnAdapterIsTheGateResponse`, `TestErrAccountErasedIs410` |
| The rate limit is Python's window arithmetic, 429 body and headers, under Python's key | `TestRateLimitedRouteAnswersPythons429`, `TestWindowAndDecideMatchPythonForEveryRecordedSequence`, `TestDecideRules`, `TestEffectiveMaxMatchesPython` |
| A limiter outage serves a fail-open route (counted) and refuses a fail-closed one with 503; shadow mode counts and allows | `TestLimiterOutageIsAllowedOrRefusedByPolicy`, `TestLimiterShadowModeCountsAndAllows`, `TestLimiterOutageAndMissingSubjectMatchPython` |
| The limiter subject: uid, the principal's key identity, the client address (A3), or the unit's own | `TestAPIKeySubjectUsesThePrincipalsRateKey`, `TestUIDSubjectWithNoTenantIs401`, `TestA3IPSubjectCountsInTheSharedLimiter`, `TestCustomSubjectIsLeftToTheUnit`, `TestClientAddress` |
| The deadline answers Python's bare 504 and bounds authentication; a handler that succeeds late is served (A1); a client that leaves cancels its call (A2) | `TestA1DeadlineErrorIs504AndLateSuccessIsServed`, `TestDeadlineBoundsAuthentication`, `TestDeadlineExceededIsPythonsBare504`, `TestA2ClientDisconnectCancelsTheCall` |
| The clock-skew refusal is Python's for every recorded header | `TestClockSkewMatchesPythonThroughTheShell`, `TestClockSkewMatchesPythonForEveryRecordedHeader` |
| A declared reason is served with its status, detail and header; a non-error status, a body that does not marshal and a panic are 500s; a panic is reported once without its value | `TestDeclaredReasonIsServedWithItsStatusDetailAndHeader`, `TestAnErrorWithANonErrorStatusIs500`, `TestABodyThatDoesNotMarshalIs500`, `TestPanicIs500ReportedOnceWithoutItsValue` |
| `Invalid` and `BadJSON` are FastAPI's 422 shapes; a `JSONBody` route's malformed body carries CPython 3.11's decoder message and position (`pyjson.go`) | `TestInvalidMatchesFastAPIsValidationErrors`, `TestA9BadJSONIsFastAPIs422`, `TestPyDecodeErrorMatchesCPython` |
| 404 and 405 are Starlette's; HEAD on a GET route is 405 (A7); `Allow` lists every method (A8) | `TestNoRouteAndWrongMethodMatchStarlette`, `TestRoutingResponsesMatchFastAPI`, `TestA7HeadOnAGetRouteIs405`, `TestA8AllowListsEveryMethodThePathAccepts` |
| A handler's output is served as given, without HTML escaping; a handler sees only the headers its policy lists | `TestOutputStatusHeaderAndBodyAreServedAsGiven`, `TestHandlerSeesOnlyTheHeadersItsPolicyLists` |
| A stream writes after the headers, is counted once, keeps its status on failure and is bounded by `StreamMax` | `TestStreamWritesAfterTheHeadersAndIsCountedOnce`, `TestPlainStreamRunsWithoutACall`, `TestStreamFailureKeepsTheStatusAndRecordsTheReason`, `TestStreamPanicIsRecordedOnce`, `TestStreamIsBoundedByStreamMax` |
| CORS is Starlette's for every recorded case; with no configured origin no browser origin is allowed | `TestCORSMatchesStarletteThroughTheShell`, `TestCORSMatchesStarletteForEveryRecordedCase`, `TestNoConfiguredOriginAllowsNoBrowserOrigin` |
| D6: the one request line has fixed keys and a salted tenant hash; no uid, path, query, body, header or error text | `TestD6LogLineCarriesNoUID`, `TestLogFieldsAreAFixedSetOfKeys` |
| `QuietSuccess` drops only the success lines; every request is still counted | `TestQuietSuccessLogsOnlyFailures` |
| Metric labels are bounded: the method and the status class come from closed sets | `TestMethodLabelIsBounded`, `TestStatusClassIsBounded` |
| D10: the shell reads no environment | `TestD10ShellReadsNoEnvironment` |
| `Serve` listens on two ports and keeps health, readiness and metrics off the API port; `/readyz` asks every probe and hides its error | `TestServeListensOnTwoPortsAndKeepsMetricsOffTheAPIPort`, `TestReadyzAsksEveryProbeAndHidesItsError`, `TestServeRefusesAMissingAddressOrGrace` |
| Shutdown drains the request in flight; when the grace ends every `Call` reports an error and the request is counted `shutdown` | `TestServeDrainsTheRequestInFlight`, `TestServeGraceElapsedEndsEveryCall` |
| `apitest`: the manifest reader reads what PyYAML reads and refuses what it does not support; `CheckPolicies`, `ScanLogs`, `CheckSeries` and `CheckDepartures` report what they claim to; the kit stops serving once a uid reaches the log | `TestManifestParsesLikePyYAML`, `TestYAMLSubsetRefusesWhatItDoesNotRead`, `TestRatePoliciesParseLikePython`, `TestCheckPoliciesAgainstTheManifest`, `TestScanLogsFailsOnAFixtureUID`, `TestCheckSeriesAppliesMountsArithmetic`, `TestCheckDeparturesNeedsACaseOrAnExistingTestForEveryID`, `TestKitRefusesToServeAfterAUIDReachesTheLog`, `TestKitMountsWithTestAuthenticatorsAndRefusesWithoutAGateOrLimiter` |
