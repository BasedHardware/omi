# authsession

The sign-in unit: the five `/v1/auth` routes of `backend/routers/auth.py`. Design, crash and
race table and departures: [`docs/ports/authsession/DESIGN.md`](../../../docs/ports/authsession/DESIGN.md).
Oracle: [`ORACLE.md`](../../../docs/ports/authsession/ORACLE.md).

A sign-in is three states. `authorize` stores a `Session` (Pending) and sends the browser to
the provider. The provider's callback takes the `Session`, exchanges the provider code and
stores a `Grant` (Granted) under a one-time code. `token` redeems the `Grant` against the PKCE
verifier. The package does no I/O: Redis, the providers, Firebase and the signer are ports
(`ports.go`), each taking the request's `apix.Call`.

| File | What is in it |
| --- | --- |
| `unit.go` | `Unit(p Ports) apix.Unit`, the five routes and their policy |
| `flow.go` | `Binding`, `Session`, `Grant`, `Credentials`; `Grant.Redeem` and the PKCE hash check |
| `handlers.go` | the four handlers: decode, ports and rules, encode |
| `wire.go` | query and form decoding, FastAPI's 422 entries, response encoding |
| `refusals.go` | adapter errors and rule refusals mapped to Python's status and detail, with a reason |
| `reasons.go` | every reason the unit records |
| `ports.go` | `Store`, `Providers`, `Identity`, `Minter`, `Referrals`, `IDs`, `DevIdentity`, and the typed errors an adapter returns |
| `rules/` | pure decisions: redirect grammar and allow-list, PKCE syntax, URL builders, the two pages, form and header decoding |

## Rules and the tests that hold them

Handler tests run on a real Redis and live beside the store adapter
(`internal/adapters/authsessionstore`), because a unit's tests may not import an adapter.

| Rule | Test |
| --- | --- |
| A `Session` or `Grant` cannot be built without a provider, a parsed redirect URI and a parsed challenge; a grant's credentials come from its session's provider | `TestSignInRecordCannotBeBuiltFromUncheckedValues` |
| A grant is redeemed only by its exact redirect URI and the verifier that hashes to its challenge; the redirect is checked first | `TestGrantIsRedeemedOnlyByItsRedirectAndVerifier` |
| The verifier check gives Python's outcome and detail on every vector | `TestVerifierCheckMatchesPython` |
| Both comparisons of a caller's value with a stored one are `subtle.ConstantTimeCompare` | `TestSecretComparisonsUseConstantTime` |
| `Reasons()` lists every declared reason once, as metric-safe names | `TestReasonsAreAClosedListOfMetricSafeNames` |
| Every rule cause maps to its own reason | `TestEveryRuleCauseHasItsOwnReason` |
| Five routes, Python's methods and patterns, each with a full policy: no credential, no deletion gate, bounded body | `TestUnitMountsFiveRoutesEachWithAFullPolicy` |
| A unit with a missing port has no routes | `TestUnitDoesNotMountWithAMissingPort` |
| A missing required field or an unparsable boolean is FastAPI's 422, decided before any port is called | `TestRequestsAreRefusedAtTheBoundaryBeforeAnyPort` |
| Defaults are FastAPI's: an empty form value is absent, the last repeated value wins | `TestRequestWithoutAFormDefaultsAreFastAPIs` |
| Pages and token responses are `no-store`; pages are HTML sent as it is | `TestEncodedResponsesAreNeverCacheable` |
| A full sign-in works, and each single-use value works once | `TestSignInRunsAuthorizeCallbackTokenAndEachValueWorksOnce` |
| One code, two concurrent token requests: exactly one succeeds | `TestOneCodeRedeemsOnceUnderConcurrency` |
| One state, two concurrent callbacks: exactly one proceeds, and the provider is called once | `TestOneStateIsTakenOnceUnderConcurrency` |
| Every authorize refusal has Python's status and detail and its own reason | `TestAuthorizeRefusals`, `TestAuthorizeAnswers` |
| Every callback refusal has Python's status and detail; a refused or failed callback still spends its state; no provider call without a code | `TestCallbackRefusals` |
| Apple's first-authorization name reaches the display-name update, once | `TestAppleCallbackCarriesTheFirstAuthorizationName` |
| Every token refusal has Python's status and detail; a refused redemption still spends the code | `TestTokenRefusals` |
| Redis down is 503 on every route, with no provider call | `TestStoreDownFailsClosedOnEveryRoute` |
| The local-development route answers 404 unless the emulator port is wired | `TestLocalDevRouteDoesNotExistWithoutTheEmulator` |

Rules in `rules/`, each compared with the Python helper it ports through
`rules/testdata/vectors.json` (written by `rules/testdata/gen_vectors.py` from the source of
`backend/routers/auth.py`):

| Rule | Test |
| --- | --- |
| The redirect grammar: printable ASCII, http only to a loopback origin with no userinfo and a real port, any other scheme only from the allow-list | `TestRedirectURIRules`, `TestSchemeAllowListRules` |
| Go never accepts a redirect URI Python refuses; where both refuse, the detail is Python's | `TestRedirectNeverAcceptsWhatPythonRefuses`, `TestRedirectRefusalsCarryPythonsDetail` |
| Every redirect shape the shipped clients send is accepted | `TestRedirectAcceptsEveryShapeTheClientsSend` |
| PKCE challenge and verifier syntax | `TestChallengeMatchesPython`, `TestVerifierSyntaxMatchesPython` |
| A stored record always has a positive lifetime | `TestTTLRules` |
| Providers are a closed set | `TestProviderRules` |
| The 307 `Location` is Python's, byte for byte | `TestAuthorizeLocationMatchesPython`, `TestQuoteRules` |
| The URL the code is delivered to is Python's | `TestCallbackURLMatchesPython` |
| The flow label and the provider-error class | `TestFlowIDMatchesPython`, `TestDenialMatchesPythonsBoundedError` |
| The callback page is Jinja's output byte for byte, and the constants are the templates Python serves | `TestCallbackPageMatchesJinjaByteForByte`, `TestPagesAreTheTemplatesPythonServes`, `TestScriptAndHTMLEscapingMatchJinja`, `TestScriptStringEscapesWhatJSONLeavesToTheReader` |
| Form, boolean, cookie and Accept decoding | `TestFormRules`, `TestBoolRules`, `TestHeaderRules` |
| Apple's `user` field | `TestAppleUserNameMatchesPython` |

## Python's `auth_flow_events_total` in terms of route and reason

| Python stage / failure_class | Route | Reason |
| --- | --- | --- |
| `authorize_validated` failed, `unsupported_provider` | authorize | `provider_unsupported` |
| `authorize_validated` failed, `http_400` | authorize | `redirect_*`, `pkce_challenge_*`, `pkce_method_refused`, `legacy_client_page` |
| `authorize_redirect_created` succeeded | authorize | `ok` |
| `provider_callback_received` failed | callback | `consent_cancelled`, `provider_error`, `provider_error_other` |
| `provider_callback_session_lookup` failed | callback | `session_unknown`, `session_corrupt`, `session_provider_mismatch` |
| `provider_token_exchange` failed | callback | `provider_not_configured`, `provider_refused`, `provider_incomplete`, `provider_unreachable`, `provider_code_missing` |
| `auth_code_created` succeeded | callback | `ok` |
| `token_exchange_validated` failed | token | `grant_unsupported` |
| `auth_code_lookup` failed | token | `code_unknown`, `code_corrupt` |
| `auth_code_validated` failed | token | `redirect_mismatch` |
| `pkce_verified` failed | token | `pkce_verifier_missing`, `pkce_verifier_malformed`, `pkce_verifier_mismatch` |
| `firebase_custom_token_generation` failed | token | `identity_*`, `mint_failed`, `mint_unavailable` |
| `token_exchange_completed` succeeded | token | `ok` |
| (no Python equivalent: the error was swallowed) | any | `store_unavailable` |

## Not ported, on purpose

Listed with evidence in the DESIGN note's Subtract table: the pre-binding grant format, the
unused Apple ID-token verifier, the referral claim (a no-op `Referrals` port), the stage
counter and its open `app_build` label, and multipart form bodies. Two smaller differences:
`AppleUserName` counts only string name parts (Python stringifies any JSON value), and an
Apple exchange with every Apple key set but no `BASE_API_URL` answers the general
"not properly configured" detail instead of `BASE_API_URL not configured`.
