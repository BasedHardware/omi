# authsession: oracle

Written 2026-12-10. Python read at `e9e08bd04a0`. Harness state read at `origin/go-port/integration` `72203ffa5ca`.

## State, in one paragraph

The parity harness is not runnable yet: `cmd/parityd`, the recorder (`backend/testing/port_goldens`) and the `parity`, `parity-record`, `parity-selftest` and `parity-mutate` targets are not on `go-port/integration`, and `apitest.Handler` answers "not built yet". So **the corpus is unrecorded**: all 64 cases have `"then": null` and there is no `PARITY` line to quote. What the unit rests on today is three other things, each stated with its layer below: vectors generated from the Python source, Go tests on a real Redis and a loopback provider stub, and a hand mutation run. Nothing here is oracle-compared.

## 1. Parity corpus (`parity/corpus/authsession/`, 64 cases, unrecorded)

Floor in `parity/units.json`: 30. Each file is `parity-case/v1` with `given` and `when`, `then` null and `expect_go` null. Every value is synthetic.

| Route | Cases | What they cover |
| --- | --- | --- |
| `GET /v1/auth/authorize` | 27 | the 307 per provider, `select_account`, no client state, the three loopback spellings, the desktop scheme; every refusal (provider, redirect, challenge, method, the two 422s); the expired-link page and its JSON twin; departures A1 (three shapes), A2, A5 |
| `GET /v1/auth/callback/google` | 12 | the page (with and without client state, loopback redirect, a state that needs escaping), consent refused, unknown state, no state, provider refusal, a 200 without an access token; departures A3, A6, A9, A11 |
| `POST /v1/auth/callback/apple` | 6 | the page, the first-authorization name, the 422, a denial, provider refusal, a 200 without an ID token |
| `POST /v1/auth/token` | 17 | redemption per provider and redirect, the custom token, the Apple name update; every refusal (grant type, absent code, redirect, three verifier refusals, the 422, Firebase refusal); departures A4, A5, A7, A8, A9, A12 |
| `POST /v1/auth/local-dev/custom-token` | 1 | the 404 |
| store outage | 3 of the above | A5, one per route, through `given.faults` |

Shapes this corpus assumes that the harness has not published (request `requests/harness-redis-after.md`): `given.redis` as `{"<key>": {"value": "<string>", "ttl_seconds": 300}}`; a form body as `when.form`, a list of pairs; a Redis fault as `{"port": "redis", "nth": 1, "fault": "transient"}`; provider stub lanes `oauth.google.token`, `oauth.apple.token`, `firebase.signin`, `firebase.accounts_update`. When `docs/port-lane.md` lands, `gen_corpus` output is regenerated to its shapes; the case ids stay.

**Expiry at the boundary second and replay of each single-use value.** One request cannot show either: a replay is the second of two requests, and a TTL boundary needs Redis time to pass. In the corpus, "already used" and "expired" are both the case with no record (`authsession-callback-google-session-unknown`, `authsession-token-code-absent`), which is exactly what Go observes after either. The two-request and time-dependent forms are Go tests on a real Redis (section 3).

**Cases expected to differ from Python when recorded** (each is a departure in `DESIGN.md`; only the captain sets `expect_go`):

| Departure | Case | Python | Go |
| --- | --- | --- | --- |
| A1 | `authsession-authorize-http-userinfo-refused`, `-http-nonascii-refused`, `-http-bad-port-refused` | — | 400, loopback or malformed detail |
| A2 | `authsession-authorize-unlisted-scheme-refused` | — | 400 `redirect_uri scheme 'example-unlisted' is not permitted` |
| A3 | `authsession-callback-google-session-taken` | — | session removed (needs `redis_after`) |
| A4 | `authsession-token-code-absent` | — | — |
| A5 | `authsession-authorize-store-down`, `-callback-store-down`, `-token-store-down` | — | 503 |
| A6 | `authsession-callback-google-missing-code` | 400 after one provider call | 400, no provider call |
| A7 | `authsession-token-identity-needs-confirmation` | — | 502 |
| A8 | `authsession-token-access-token-reserved-chars` | — | `postBody` percent-encoded |
| A9 | `authsession-callback-google-ok`, `authsession-token-google-ok` | — | `Cache-Control: no-store` |
| A10 | every refusal case | — | not on the wire: asserted through the reason, by the Go tests |
| A11 | `authsession-callback-google-session-for-apple` | — | 400 `Invalid auth session` |
| A12 | `authsession-token-legacy-grant-refused` | — | 400 `Invalid or expired code` |

Two more differences the recorder will show that are not design departures: the Apple exchange's `client_secret` (a fresh ES256 signature every time, on both sides: `requests/harness-signed-effects.md`), and `custom_token` unless the recorder and the kit share one synthetic key.

## 2. Vector parity for the pure rules (unit-tested)

`internal/api/authsession/rules/testdata/gen_vectors.py` parses `backend/routers/auth.py`, executes only its pure helpers (it never imports the module), and writes `vectors.json`; it also renders `auth_callback.html` with Jinja and regenerates `rules/pages_text.go` from the two templates. Run with the backend virtualenv, no network, no credentials. No expected value in `vectors.json` was typed.

| Vector set | Rows | Python helper | Go |
| --- | --- | --- | --- |
| redirect | 74 | `_validate_redirect_uri` | `rules.ParseRedirectURI`: never accepts what Python refuses; Python's detail where both refuse |
| challenge | 19 | `_validate_pkce_challenge` | `rules.ParseChallenge`, equal on every row |
| verifier | 15 | `_verify_pkce_code_verifier` | `rules.CheckVerifier` and `Grant.Redeem`, equal on every row |
| flow id | 11 | `_auth_flow_id_from_state` | `rules.FlowID` |
| callback URL | 24 | `_build_callback_redirect_url` | `rules.CallbackURL` |
| provider error | 13 | `_bounded_provider_error` | `rules.ClassifyDenial` |
| Apple user | 17 | `_parse_apple_user_name` | `rules.AppleUserName` |
| authorize location | 3 × 3 | `_google_auth_redirect`, `_apple_auth_redirect` through Starlette | `rules.AuthorizeLocation` |
| script and HTML escaping | 11 | Jinja `tojson`, markupsafe | `rules.JSString`, `rules.HTMLEscape` |
| callback page | 4 | Jinja render of `auth_callback.html` | `rules.CallbackPage`, byte for byte |

Command and result (2026-12-10, worktree at `be7ca19ec87`): `go test -race -count=1 ./internal/api/authsession/...` → `ok` for both packages.

## 3. Go tests on the real thing (emulator-tested)

Command (2026-12-10): `./scripts/with-redis.sh go test -race -count=1 ./internal/api/authsession/... ./internal/adapters/authsessionstore/ ./internal/adapters/oauthproviders/` → four packages `ok`; the store package ran 81 test and subtest cases, 0 skipped, on a private `redis-server`.

- **Concurrency, the brief's required test:** `TestOneCodeRedeemsOnceUnderConcurrency` (two goroutines, one code, real Redis, 40 rounds, through the real token handler): exactly one success and one `code_unknown` every round. `TestOneStateIsTakenOnceUnderConcurrency` does the same for the callback and also asserts the provider was called once per round.
- **Replay of each single-use value:** `TestSignInRunsAuthorizeCallbackTokenAndEachValueWorksOnce`.
- **Expiry:** `TestExpiredRecordIsAbsentAndOneNotYetExpiredIsTaken` (a record in its last second is taken; one Redis has expired is absent). The store compares no clock of its own: Redis is the only expiry.
- **Provider exchanges from recorded fixtures by a loopback stub:** `internal/adapters/oauthproviders/testdata/` (13 synthetic fixtures) served by `httptest`.

## 4. Mutation run (by hand, 2026-12-10)

In a scratch copy of the tree (never committed), one change at a time, then `./scripts/with-redis.sh go test -count=1` on the unit's packages. 14 of 14 mutants killed.

| # | Mutant | Tests that went red |
| --- | --- | --- |
| M1 | take is `GET` then `DEL` instead of `GETDEL` | `TestOneCodeRedeemsOnceUnderConcurrency`, `TestOneStateIsTakenOnceUnderConcurrency` |
| M2 | take is `GET`, never deleted | 8, including both concurrency tests, `TestSessionIsTakenExactlyOnce`, `TestCorruptRecordIsRefusedAndStillRemoved` |
| M3 | verifier hash compared with `==` instead of constant time | `TestSecretComparisonsUseConstantTime` |
| M4 | verifier hash check always passes | `TestGrantIsRedeemedOnlyByItsRedirectAndVerifier`, `TestTokenRefusals`, `TestVerifierCheckMatchesPython`, `TestSecretComparisonsUseConstantTime` |
| M5 | redirect URI at token compared by prefix | `TestGrantIsRedeemedOnlyByItsRedirectAndVerifier`, `TestSecretComparisonsUseConstantTime` |
| M6 | record written without its lifetime | `TestSessionIsWrittenInPythonsShapeWithItsLifetime`, `TestGrantIsWrittenInPythonsShapeAndRedeemedExactlyOnce` |
| M7 | a Redis error on take read as "absent" | `TestRedisDownIsUnavailableOnEveryCall`, `TestStoreDownFailsClosedOnEveryRoute` |
| M8 | a Redis error on write ignored | the same two |
| M9 | userinfo allowed before a loopback host | `TestRedirectURIRules`, `TestAuthorizeRefusals` |
| M10 | backslash allowed in a redirect URI | `TestRedirectURIRules` |
| M11 | any well-formed scheme allowed | `TestRedirectURIRules`, `TestSchemeAllowListRules`, `TestAuthorizeRefusals`, `TestCorruptRecordIsRefusedAndStillRemoved` |
| M12 | custom token minted when Firebase asks for confirmation | `TestSignInThatFirebaseDidNotCompleteMintsNothing` |
| M13 | session not bound to its provider | `TestCallbackRefusals` |
| M14 | a Google callback with no code still calls the provider | `TestCallbackRefusals` |

M3 is a timing-only change, which no behaviour test can see; it is caught because `TestSecretComparisonsUseConstantTime` reads `flow.go` and requires every comparison in `Redeem` and `verifierMatches` to be `subtle.ConstantTimeCompare(...)` against 1. The run was made before the unit was bound to `apix` (the store then called `redis.Do("GETDEL")` directly; it now calls `redisx.GetDel`). The mutated lines' logic is unchanged, but the run has not been repeated on the bound code, and `make parity-mutate` has never run.

## Cost table

No Firestore read or write on any route, in either runtime (the referral claim is not ported). The harness's `cost` block has no field for Redis or for unbilled outbound calls, so these are counted here:

| Route | Python Redis | Go Redis | Outbound |
| --- | --- | --- | --- |
| authorize | 1 `SET` | 1 `SET` | 0 |
| callback | 2 commands | 1 `GETDEL`, 1 `SET` | 1 token POST (Go: 0 without a code) |
| token | 2 commands | 1 `GETDEL` | with `use_custom_token`: 1 `signInWithIdp`, plus 1 `accounts:update` on a first Apple sign-in with a name |
| local-dev | 0 | 0 | 0 |

`cost_over` is expected to be 0: the only difference is one command fewer on token and zero calls for a callback without a code.

## To finish when the harness lands

1. Merge `origin/go-port/integration`; read `docs/port-lane.md`; reshape `given.redis`, `when.form` and the fault entries if they differ.
2. Add `cmd/parityd/unit_authsession.go` (sketch in `requests/parityd-registration.md`).
3. `make parity-record UNIT=authsession`, then `make parity UNIT=authsession`, `parity-selftest`, `parity-mutate`; put the `PARITY` line here and in the commit.
4. Hand the departure cases (table in section 1) to the captain for `expect_go`.
