# firebaseauth

Verifies Firebase ID tokens for the listen edge (`cmd/listend`, Phase 1 PR3 of the
listend RFC) and compares the edge's verdict with Python's handshake. **Shadow
only:** Python's `get_current_user_uid_ws_listen` still authenticates every socket.
Nothing here is wired into a binary yet.

`New(Config)` takes the Firebase project id, an `*http.Client` with a timeout, and a
`clock.Clock`. `Verify(ctx, token)` returns the uid (`sub`), a `*RejectedError` with a
closed `Reason`, or an error wrapping `ErrKeysUnavailable`. The package never logs. A
token, kid or uid never appears in an error or a metric.

## Rules and the tests that hold them

| Rule | Test |
| --- | --- |
| A valid RS256 token signed by a JWKS key returns its `sub` | `TestVerifyAcceptsValidToken` |
| `alg` must be `RS256`. `none`, `HS256`, `RS384` and a missing alg are refused before any key fetch | `TestVerifyRejectsWrongAlgorithm` |
| `aud` must be the project id (a string), `iss` the project's Secure Token issuer, and `sub` a non-empty string of at most 128 characters. `exp` and `iat` are required | `TestVerifyRejectsBadClaims` |
| A missing `kid`, a wrong key, a tampered payload or a malformed token is refused | `TestVerifyRejectsHeaderAndSignature` |
| `exp`, `iat` and `auth_time` are checked against the injected clock with `ClockSkew` (0 to 60 s; 0 matches `firebase_admin`). The boundaries are inclusive, as in google-auth | `TestVerifyClockSkewBoundaries` |
| The config must be safe: https JWKS URL, a bounded client timeout, and bounded skew and body limits | `TestNewRejectsUnsafeConfig` |
| Reasons are a closed set of fixed names | `TestReasonNamesAreClosed` |
| The JWKS is cached for `Cache-Control: max-age` less `Age`, clamped to 1 min–24 h. A missing or unreadable max-age gives 1 h | `TestKeysCachedForMaxAge`, `TestCacheTTLClampsAndDefaults` |
| An unknown kid forces one refresh (key rotation)... | `TestRotatedKidForcesOneRefresh` |
| ...but at most one per `UnknownKeyCooldown` (1 min), so invented kids cannot amplify into JWKS fetches | `TestUnknownKidCooldown` |
| Fails closed: a 5xx, a timeout, a non-JWKS body, an empty set, or expired keys during an outage verify nothing. A failed fetch is not retried within `FailureBackoff` (5 s) | `TestJWKSFailureFailsClosed`, `TestJWKSTimeoutFailsClosed` |
| A JWKS body over `MaxKeysBytes` (64 KiB) is refused | `TestOversizedJWKSRejected` |
| Only RSA keys of at least 2048 bits with a kid, `use` sig or unset, and `alg` RS256 or unset are kept. A duplicate kid keeps the first | `TestParseKeysSkipsUnusable` |
| Concurrent callers share one fetch, on first use, on expiry and on unknown kids. One caller's cancellation does not cancel it | `TestConcurrentVerifyCoalescesFetches`, `TestCallerCancelDoesNotCancelSharedFetch` |
| `ExtractUnverifiedSubject` reads `sub` without authenticating, for cohort bucketing only | `TestExtractUnverifiedSubject` |

## Shadow comparator

`NewShadow(reg)` registers `omi_listend_auth_shadow_total{agree}` on the binary's
registry, never the global one. `Record(EdgeOutcomeOf(err), python)` counts one handshake.
A successful WebSocket dial gives `PythonAccepted`. Only an HTTP 403 with
`X-Omi-Edge-Auth-Verdict: rejected` gives `PythonRejected`. Other dial failures
produce no verdict. Later WebSocket close codes do not affect the comparison.
The label takes five values: `agree_allow`, `agree_deny`, `edge_allow_python_deny`,
`edge_deny_python_allow`, `edge_unavailable`. All five are exported at zero from the start.
(`TestShadowCompareTable`, `TestEdgeOutcomeOf`,
`TestShadowMetricCountsEveryOutcome`, `TestNewShadowNeedsOwnRegistry`, `TestShadowResultNames`.)

Expected disagreement, to read before the Phase 2 gate (agreement ≥ 99.99% over 7 days):
- Python accepts `ADMIN_KEY<uid>` tokens (first-party smoke tests); the edge refuses them.
  These count as `edge_deny_python_allow`.
- Python does not mark a `CertificateFetchError` as a token rejection. A failed dial
  without the rejection marker produces no comparison. If Python accepts the socket
  and then closes it with code 4001, an edge allow counts as `agree_allow`.
