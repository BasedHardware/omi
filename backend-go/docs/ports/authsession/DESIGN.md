DESIGN: Port the five `/v1/auth` routes to a Go API unit in which a sign-in is a typed three-state machine, every single-use value is consumed by one atomic Redis `GETDEL`, and every refusal has a closed reason.

Unit `authsession`, lane `gp-15-authsession`, written 2026-12-10T22:07Z. Python read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551` (the brief was rendered at `325ade58b06`; `git diff 325ade58b06 e9e08bd04a0 -- backend/routers/auth.py backend/database/redis_db.py backend/templates` was not needed: every line number below was read at `e9e08bd04a0`). Status: draft, staged, not merged or deployed.

## Python behaviour being replaced

`backend/routers/auth.py` (1,344 lines) mounts five routes under `/v1/auth`. None takes a credential.

| Route | What it does | Lines |
| --- | --- | --- |
| `GET /v1/auth/authorize` | Checks `provider` (`google`, `apple`), `redirect_uri` and the PKCE challenge (S256 only). Stores a session under a new uuid4 with TTL 300 s, then answers 307 to the provider's consent page with `state=<session id>`. A request with no challenge for `omi://auth/callback` from a browser gets a static 400 page. | `320-434`, `65-128`, `157-168`, `828-880` |
| `GET /v1/auth/callback/google` | Looks the session up by `state`, posts the provider code to Google's token endpoint, stores the provider tokens under a new uuid4 auth code with TTL 300 s, and renders `auth_callback.html`, which sends the browser to `redirect_uri?code=<auth code>&state=<client state>`. | `437-505`, `895-970`, `239-250` |
| `POST /v1/auth/callback/apple` | The same for Apple (`response_mode=form_post`), with an ES256 client-secret JWT. Carries the first-authorization name from the `user` form field. | `523-607`, `973-1085`, `1194-1229`, `508-520` |
| `POST /v1/auth/token` | Reads and deletes the auth code, checks `redirect_uri` equality and the PKCE verifier, returns the provider tokens and, when `use_custom_token` is true, a Firebase custom token for the uid that `accounts:signInWithIdp` returns. | `610-825`, `176-194`, `1088-1191` |
| `POST /v1/auth/local-dev/custom-token` | 404 unless `FIREBASE_AUTH_EMULATOR_HOST` is set; then creates the emulator user if absent and mints an emulator custom token for the posted uid. | `1291-1344` |

Redis (`backend/database/redis_db.py:974-1006`): `set_auth_session` `SET auth_session:{id} <json> EX ttl`; `get_auth_session` `GET`; `set_auth_code` `SET auth_code:{code} <json> EX ttl`; `get_auth_code` `GET`; `delete_auth_code` `DEL`. There is no delete for a session. All five helpers are wrapped in `try_catch_decorator` (`redis_db.py:145-160`), which logs any exception and returns `None`. No other module reads or writes either key (`git grep` for `auth_session`, `auth_code` at this commit finds only these helpers and `routers/auth.py`).

Outbound HTTP uses `get_auth_client()` (`backend/utils/http_client.py:596-615`): 10 s total, 2 s connect, keep-alive off.

Observability today: `auth_flow_events_total{provider,stage,outcome,failure_class,app_build}` and `auth_flow_duration_seconds` (`backend/utils/metrics.py:1629-1642`), plus log lines that carry the flow id, redirect URIs on a mismatch (`auth.py:690-692`) and the Firebase uid on success (`auth.py:1142`, `1180`, `1343`).

Configuration read per request with `os.getenv`: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `APPLE_CLIENT_ID`, `APPLE_TEAM_ID`, `APPLE_KEY_ID`, `APPLE_PRIVATE_KEY`, `BASE_API_URL`, `FIREBASE_API_KEY`, `FIREBASE_AUTH_EMULATOR_HOST`, and `ENCRYPTION_SECRET` for the referral cookie. **Not read:** the production values of these variables. The main API's deployment values are not in the repository (`backend/charts` holds only the listen, pusher and secret charts), and this lane has no production access. Nothing in the design depends on a value: a provider whose configuration is absent answers as Python does.

Route policy: `POST /v1/auth/local-dev/custom-token` has a manifest entry (`backend/route_policy_manifest.yaml:3657-3679`: public, no rate limit, `default_method`, `first_party_app`, data domain `auth`). The other four are on the legacy-missing baseline (`backend/route_policy_legacy_missing_routes.txt:98-99`, `350-351`), so their policy is **first stated in Go**: `AuthNone`, rate limit `none`, timeout `Default`, `MaxBodyBytes` 64 KiB, surface `app`, data domain `auth`, request headers `accept`, `cookie`, `content-type`.

## Subtract: Python not ported

| Python | Evidence | Go |
| --- | --- | --- |
| Legacy auth-code format (a stored value without a `credentials` key is returned with no `redirect_uri` or PKCE check), `auth.py:736-738` | The only writer of `auth_code:{code}` is `_auth_code_data_from_session` (`auth.py:197-213`), which always writes `credentials`; the TTL is 300 s, so no older record can exist | A stored grant without `credentials` is refused as `code_unknown` |
| `_verify_apple_id_token`, `auth.py:1232-1271` | No caller (`git grep _verify_apple_id_token` finds only its definition) | Not ported |
| Referral claim on first sign-in: cookie check at `auth.py:216-224`, claim and analytics event at `auth.py:1144-1168` (`database/referrals.py`, `utils/referrals.py`) | The brief assigns it to another unit | A `Referrals` port whose default does nothing; request `requests/referral-claim-port.md` |
| `auth_flow_events_total` and its `app_build` label, `auth_flow_duration_seconds` | Superseded by the shell's `omi_api_requests_total{unit,route,reason}`: each stage/outcome pair maps to one route and reason (table in `README.md`). `app_build` is an open label read from request headers | Not ported |
| `multipart/form-data` bodies on the three POST routes (FastAPI `Form` accepts them) | Every client posts `application/x-www-form-urlencoded`: `app/lib/services/auth_service.dart:830`, `desktop/macos/Desktop/Sources/AuthService.swift:1536`, `desktop/windows/src/main/auth/omiAuth.test.ts:131`; Apple's `form_post` is urlencoded | A multipart body is `invalid_request` (422) |
| Local-dev emulator branch | Runs only where `FIREBASE_AUTH_EMULATOR_HOST` is set, which the Python comment at `auth.py:1284-1289` ties to local harnesses | Ported behind its own `DevIdentity` port, which the mount file fills only when the emulator host is configured; otherwise the route answers the same 404 |

## Reads

- Redis `GETDEL auth_session:{state}` (callback), `GETDEL auth_code:{code}` (token).
- Request: query, urlencoded form body, `Accept`, `Cookie` (`omi_desktop_referral`, passed to the `Referrals` port only).
- Configuration, once, in `cmd/apid/mount_authsession.go` through `b.Env`: the variables listed above plus `SERVICE_ACCOUNT_JSON` (signer for `Minter`), `FIREBASE_PROJECT_ID` (display-name update) and `AUTH_REDIRECT_SCHEMES` (new; see A2).
- No Firestore read. No object read.

## Writes

- Redis `SET auth_session:{uuid4} <json> EX 300` (authorize), `SET auth_code:{uuid4} <json> EX 300` (callback). Key names and JSON field names are Python's exactly, so either runtime can finish a flow the other began.
- External calls: `POST https://oauth2.googleapis.com/token`, `POST https://appleid.apple.com/auth/token` (form bodies), `POST https://identitytoolkit.googleapis.com/v1/accounts:signInWithIdp` (JSON), and, on an Apple first authorization that carries a name, `accounts:update` for the display name.
- No Firestore write, no queue job, no object write.

Session JSON (`auth.py:397-407`): `provider`, `redirect_uri`, `state` (always present, may be null), `flow_type` (`user_auth`), `code_challenge`, `code_challenge_method`, `auth_flow_id`, `created_at` (float seconds), `referral_code` (null without a referral). Grant JSON (`auth.py:202-213`): `credentials` (a JSON string of `provider`, `id_token`, `access_token`, `provider_id`, optional `full_name`), `redirect_uri`, `code_challenge`, `code_challenge_method`, `provider`, `auth_flow_id`, `created_at`, `referral_code`.

## Cost per unit

No Firestore read or write on any route in either runtime, except the referral claim Python makes for a referred new user (one transaction on `users/{uid}`), which this unit does not port.

| Request | Python | Go |
| --- | --- | --- |
| authorize | 1 Redis `SET` | 1 Redis `SET` |
| callback | 1 `GET`, 1 `SET`, 1 provider POST | 1 `GETDEL`, 1 `SET`, 1 provider POST (0 when the request carries no provider code, A6) |
| token | 1 `GET`, 1 `DEL`, with a custom token 1 Identity Toolkit POST and a signature | 1 `GETDEL`, the same POST and signature |
| local-dev | 0 (404) | 0 (404) |

No call here is billed per request. Identity Toolkit sign-ins count toward the Firebase Authentication active-user quota in both runtimes.

## The production number that would prove it

`sum(rate(omi_api_requests_total{unit="authsession",route="/v1/auth/token",reason="ok"}[1h])) / sum(rate(omi_api_requests_total{unit="authsession",route="/v1/auth/authorize",reason="ok"}[1h]))`, the share of started sign-ins that finish, against the same ratio from Python's `auth_flow_events_total` (`stage="token_exchange_completed",outcome="succeeded"` over `stage="authorize_session_created"`). The port is right when the two ratios agree per provider and `reason="unknown"` stays at zero. Not fetched.

## The sign-in as a typed state machine

```
            authorize                 callback                      token
 request ───────────────▶ Pending ───────────────▶ Granted ───────────────▶ done
                           │ Redis                  │ Redis
                           │ auth_session:{sid}     │ auth_code:{code}
                           │ TTL 300 s              │ TTL 300 s
                           └─ taken by GETDEL       └─ taken by GETDEL
```

| State | Go type | In Redis | Leaves by |
| --- | --- | --- | --- |
| none | — | nothing | `authorize` validates and stores `Pending` |
| `Pending` | `authsession.Session` | `auth_session:{sid}`, 300 s | `Store.TakeSession` (`GETDEL`): the callback that gets the value owns the flow; any other caller sees `ErrAbsent` |
| `Granted` | `authsession.Grant` | `auth_code:{code}`, 300 s | `Store.RedeemGrant` (`GETDEL`): the token request that gets the value owns the exchange |
| done | — | nothing | — |

Invalid states are not representable:
- `rules.RedirectURI`, `rules.Challenge` and `rules.Provider` have unexported fields and one constructor each (`ParseRedirectURI`, `ParseChallenge`, `ParseProvider`). A `Session` or `Grant` is built only from them, so a stored or in-memory record cannot hold an unchecked redirect, a missing challenge or a method other than S256. Decoding a record from Redis goes through the same constructors; one that fails is `ErrCorrupt` and is refused.
- `Store.StartSession` and `Store.IssueGrant` take the TTL as a `rules.TTL` whose constructor refuses zero and negative values, and the adapter writes value and expiry in one `SET … EX` command. A record without an expiry cannot be written.
- There is no "read" on the store, only "take". A handler cannot look at a single-use value and leave it in place.
- A `Grant` always carries its PKCE challenge and its redirect URI: there is no grant type without them, which is what removes the legacy branch.

## Comparing secrets

| Secret | Where it is compared | How |
| --- | --- | --- |
| Session id (the provider `state`) | Never in the process. It is a Redis key: 122 random bits from the `IDs` port (`crypto/rand` in the adapter) | A guess is a miss on `GETDEL`; no byte comparison whose timing could leak a prefix exists in Go code |
| Auth code | The same: a Redis key, 122 random bits | The same |
| PKCE verifier | `authsession.VerifyPKCE`: `base64url(sha256(verifier))` against the stored challenge | `crypto/subtle.ConstantTimeCompare` on equal-length byte slices; lengths are fixed by the alphabet check (43 characters), so the length branch reveals nothing. Python: `hmac.compare_digest`, `auth.py:193` |
| `redirect_uri` at the token route | Byte equality with the grant's redirect URI | Not a secret (it is in the authorize URL); compared with `subtle.ConstantTimeCompare` anyway so no comparison in this unit is variable-time |
| Client `state` | Never compared by the server: it is echoed to the client, which checks it | — |
| OIDC nonce | Not used by Python (`auth.py:842-849`, `870-878` send none) and not added: the provider code goes server to server over TLS, so there is no front-channel ID token to bind | — |
| Provider client secrets, Apple key, signer key | Never compared; sent or used to sign | Held in adapter config; never in an error, log or metric |

## Redirect URI allow-list

`rules.ParseRedirectURI` is its own strict grammar, not a general URL parser, so what is checked is exactly what the browser later navigates to:
1. The whole value is printable ASCII (0x21 to 0x7E): no space, control character or backslash.
2. It starts with a scheme: a letter, then letters, digits, `+`, `-`, `.`, then `:`. The scheme is lower-cased for the checks below.
3. `http`: the rest must be `//` + host + optional `:port` + (end, or `/`, `?`, `#` and anything). Host is exactly `localhost`, `127.0.0.1` or `[::1]`, case-insensitive. Port is 1 to 5 digits, at most 65535. No userinfo.
4. Any other scheme must be in the configured allow-list (`AUTH_REDIRECT_SCHEMES`; default `omi`, `omi-computer`, `omi-computer-dev`, `com.omi.app`, the schemes the shipped clients register).
5. Everything else is refused, with Python's detail string where Python refuses too.

## Implicit state

- **Redis TTL is the only expiry.** Kept, and made the stated owner: one clock (the Redis server's) decides, so two pods with different clocks cannot disagree about whether a code is live. `created_at` in the records is the authorize time and is used only for the flow-duration reading, never for a decision. The TTL cannot be omitted (see the state machine).
- **Single use by delete-after-read.** Python reads with `GET` and deletes with a second command (`auth.py:650`, `664`), and never deletes a session (`auth.py:461`, `551`). In Go both are one `GETDEL`; the reply is the only evidence that this caller owns the value. A lost reply is a failed request and the value is gone: the user signs in again.
- **Fail-open Redis helpers.** `try_catch_decorator` turns an error into `None`. Go's adapter returns `ErrUnavailable` and every route answers 503 without proceeding (A5).
- **Env-provided client secrets, read per request.** Go reads them once in the mount file into typed config (contracts D10). A provider with incomplete configuration is represented as an absent `Providers` entry and answers Python's 500 and detail with reason `provider_not_configured`.
- **Clock skew on token expiry.** Three lifetimes are computed from the local clock: the Apple client-secret JWT (`iat` now, `exp` now + 3600 s, `auth.py:1207-1211`), the Firebase custom token (`iat` now, `exp` now + 3600 s) and the constant `expires_in: 3600` in the token response (`auth.py:751`), which describes no real token. Go keeps the three values (the first two are compared by the oracle) and takes the time from the injected `clock.Clock`. Safe because both verifiers tolerate skew and a rejected JWT fails the sign-in closed; the reason `provider_refused` or `identity_refused` rising on one pod is the signal.
- **Process-local HTTP client with keep-alive off** (`http_client.py:596-615`). Go's adapter builds one client with `DisableKeepAlives`, the same 10 s and 2 s bounds, and `safehttp.PublicDial`, so a stale pooled socket cannot fail a non-replayable POST.
- **Missing fields in stored records.** Python reads with `.get` and tolerates absent keys, except `state` (`auth.py:501`, `603`). Go writes every key Python writes, always including `state`, and refuses a record whose required fields are absent.
- **Work that outlives the request.** None in Go. Python's referral claim and analytics event run inside the request too.
- **Globals and caches.** Python: the module-level metrics and the Jinja environment. Go: none; the two pages are constants in `rules`.
- **Write order.** The grant is stored before the callback page is rendered, and the page is the only place the code appears. A crash between the two leaves a grant nobody holds the key to, which expires.

## Crash and race table

No route writes tenant data, so a concurrent account deletion sees nothing from this unit: the custom token names a uid, and the deletion gate applies when that token is later used on a tenant route. Stated per row where it matters.

| Step | What is durable | Who finishes | A retry sees | Concurrent account deletion |
| --- | --- | --- | --- | --- |
| Two token requests with one auth code arrive together | One `GETDEL` reply carries the grant; the other is nil | The request that got the grant | The loser and every later request: 400 `Invalid or expired code`, reason `code_unknown`. Exactly one success (`TestOneCodeRedeemsOnceUnderConcurrency`, real Redis) | The winner's custom token is minted for the uid; the deletion gate refuses it on use |
| Crash after `GETDEL auth_code` and before the response | Nothing: the grant is gone | Nobody. The provider tokens were only in the grant | 400 `code_unknown`; the user signs in again. Never a second delivery of the same tokens | None |
| Crash after the provider exchange and before the grant is stored | Nothing in Redis: the session was taken before the exchange, the provider code is spent at the provider | Nobody. The provider tokens existed only in memory and are lost | The browser's reload of the callback: 400 `Invalid auth session`, reason `session_unknown`; the user starts again. No half-finished record exists to be adopted by another request | None |
| Crash after the grant is stored and before the page is sent | `auth_code:{code}` for up to 300 s; the code was never sent to anyone | Nobody; it expires | As the row above | None |
| Callback replayed after success (same `state`, same or new provider code) | Session already taken | — | 400 `session_unknown`, and no provider call | None |
| Two callbacks with one `state` arrive together | One `GETDEL` reply carries the session | The request that got it | The loser: 400 `session_unknown` before any provider call | None |
| Redis unavailable on any command | Unknown: a write or a take may or may not have been applied | Nobody. The route answers 503 `store_unavailable` and makes no provider or identity call after the failure | A fresh sign-in once Redis answers. A `GETDEL` whose reply was lost has consumed the value: fail closed, never re-read | None |
| Provider returns an identity the Firebase project does not sign in (unverified or conflicting email, disabled user) | Nothing | — | `signInWithIdp` answers non-200, or 200 with `needConfirmation` or without `idToken`: no custom token is minted, 502, reason `identity_refused` or `identity_incomplete` (A7). The provider tokens are still returned only when `use_custom_token` is false, as in Python | A deleted Firebase user cannot complete `signInWithIdp` as that uid |
| `state` reused across browsers (a callback URL opened in a browser that did not start the flow) | The session, until taken | Whichever browser's callback takes it | The grant is bound to the PKCE challenge and redirect URI given at authorize: the code is delivered only to that redirect URI, and only the holder of the verifier can redeem it. The second browser gets 400 `session_unknown` | None |
| Client retries the token request after a timeout | Grant gone if the first request reached Redis | — | 400 `code_unknown`; the client restarts sign-in. An `Idempotency-Key` does not revive a code: replaying a credential delivery is the thing single use forbids | None |
| Display-name update fails after sign-in | The Firebase user without a name | Nobody (Apple sends the name once) | Same as Python: the token is still returned (`auth.py:1181-1182`) | None |

## Departures from Python

| Id | Python | Go | Why it is healthier | Case |
| --- | --- | --- | --- | --- |
| A1 strict-redirect-grammar | `auth.py:97-110` validates with `urlparse`: for `http` it checks `parsed.hostname` | The grammar above: printable ASCII only, no userinfo, host matched as written | One parser decides, and it is the same reading a browser gives the value | `authsession-authorize-http-userinfo-refused`, `authsession-authorize-http-nonascii-refused`, `authsession-authorize-http-bad-port-refused` |
| A2 scheme-allow-list | `auth.py:53-62`, `112-126`: any well-formed scheme outside eight named ones | Only schemes in `AUTH_REDIRECT_SCHEMES` | The set of places a code can be sent is a list someone reviewed | `authsession-authorize-unlisted-scheme-refused` |
| A3 session-single-use | `auth.py:461`, `551` read the session and leave it | `GETDEL`: the first callback takes it | A `state` value works once | `authsession-callback-google-session-taken` |
| A4 atomic-code | `auth.py:650`, `664`: `GET`, then `DEL` | One `GETDEL` | Exactly one redemption under concurrency | `authsession-token-code-absent`; the race itself by `TestOneCodeRedeemsOnceUnderConcurrency` |
| A5 fail-closed-store | `redis_db.py:145-160`: a Redis error becomes `None`; authorize still redirects (`auth.py:410-425`), the callback still renders a page (`auth.py:484-505`), the token route answers 400 | 503 `{"detail":"Sign-in is temporarily unavailable"}` with `Retry-After: 5`, reason `store_unavailable`, and nothing after the failed command | The user is not sent to a provider for a flow that cannot finish, and an outage is counted as an outage | `authsession-authorize-store-down`, `authsession-callback-store-down`, `authsession-token-store-down` |
| A6 no-code-no-call | `auth.py:478`: a Google callback without `code` still posts to the token endpoint | 400 with Python's detail and no outbound call | No request to a provider that cannot succeed | `authsession-callback-google-missing-code` |
| A7 completed-sign-in-only | `auth.py:1136-1140`: mints when the response has `localId` | Mints only when the response also has `idToken` and `needConfirmation` is not true | The token is minted for an account Firebase actually signed in | `authsession-token-identity-needs-confirmation` |
| A8 encoded-post-body | `auth.py:1110-1117` builds `postBody` by string formatting | Each value is percent-encoded | A token containing `+`, `&` or `=` arrives intact. Identical bytes for the base64url alphabet | `authsession-token-access-token-reserved-chars` |
| A9 no-store | Token and page responses carry no cache header | `Cache-Control: no-store` on the token response and both pages; `Referrer-Policy: no-referrer` on the callback page | RFC 6749 §5.1; the page holds a one-time code | `authsession-token-google-ok`, `authsession-callback-google-ok` |
| A10 closed-reasons (contracts D3) | Free-form `failure_class` strings, exception class names as labels (`auth.py:786`, `820`, `1082`) | Every response has one of the reasons in `reasons.go`; no identifier, URI or remote text in a log (D6) | Sign-in failures can be counted by cause | every refusal case names its reason in `rules` |
| A11 provider-bound-session | `auth.py:478`, `568`: the provider is the callback route's | The session names its provider; a callback on the other provider's route answers 400 `Invalid auth session` and the session is spent | A flow finishes with the provider it started with | `authsession-callback-google-session-for-apple` |
| A12 bound-grants-only | `auth.py:736-738`: a branch for grants stored in the pre-PKCE shape, which no current writer produces | A stored grant must carry its redirect URI, challenge and provider; anything else is `ErrCorrupt`: 400 `Invalid or expired code`, and the record is removed | One grant shape, one path through redemption | `authsession-token-legacy-grant-refused` |

Not departures: statuses and detail strings for every refusal Python makes, the 307 `location` bytes, the two HTML pages byte for byte, the Redis keys and JSON, the custom-token claims.

## Decision

**Shape chosen: one unit, a typed flow in the family, two adapters.**

```
internal/api/authsession/
  unit.go        Unit(p Ports) apix.Unit; five apix.Route values with full Policy (AuthNone, GateNone, NoRateLimit, default timeout, bounded body)
  ports.go       Store, Providers, Identity, Minter, Referrals, IDs, DevIdentity (each ≤ 6 methods, each context-taking method takes apix.Call); Ports and its Validate
  flow.go        Binding, Session, Grant, Credentials; the transitions as methods; Grant.Redeem holds the constant-time comparisons
  handlers.go    decode → flow → encode
  wire.go        form and query decoding, response encoders; pages go out through Output.Stream
  refusals.go    one place that turns a rule refusal or a port error into an *apix.Error
  reasons.go     the unit's Reason constants and Reasons() (`ok` and `invalid_request` are the shell's)
  rules/         rules.go, redirect.go, pkce.go, urls.go, page.go, apple.go, pages_text.go (pure, table- and vector-tested)
internal/adapters/authsessionstore/   Store over redisx (SetEX, GetDel); IDs over crypto/rand; the unit's handler tests, on a real Redis
internal/adapters/oauthproviders/     Google and Apple token exchange, Identity Toolkit sign-in and display name, Signer (custom token from a service-account key), NoSigner, Emulator (dev identity)
cmd/apid/mount_authsession.go         config through b.Env, wiring
cmd/parityd/unit_authsession.go       the kit registration (not written: `cmd/parityd` does not exist yet; `requests/parityd-registration.md`)
```

Ports:
```go
type Store interface {
    StartSession(ctx context.Context, call apix.Call, id string, s Session, ttl rules.TTL) error
    TakeSession(ctx context.Context, call apix.Call, id string) (Session, error)   // ErrAbsent, ErrCorrupt, ErrUnavailable
    IssueGrant(ctx context.Context, call apix.Call, code string, g Grant, ttl rules.TTL) error
    RedeemGrant(ctx context.Context, call apix.Call, code string) (Grant, error)
}
type Providers interface { Exchange(ctx context.Context, call apix.Call, p rules.Provider, code string) (Credentials, error) }
type Identity interface {
    SignIn(ctx context.Context, call apix.Call, c Credentials) (Account, error)
    SetDisplayName(ctx context.Context, call apix.Call, uid, name string) error
}
type Minter interface { Mint(ctx context.Context, call apix.Call, uid string) (string, error) }
type Referrals interface {
    Accept(cookie string) (code string, ok bool)
    Claim(ctx context.Context, call apix.Call, uid, code string) error
}
type IDs interface { New() (string, error) }
type DevIdentity interface { // nil unless the emulator host is configured
    EnsureUser(ctx context.Context, call apix.Call, uid, email string) error
    Mint(ctx context.Context, call apix.Call, uid string) (string, error)
}
```

**Shape rejected: a transport-shaped port (`Redis.Get/Set/Del`, `HTTP.PostForm`) with the logic in handlers.** It is fewer lines and mirrors Python, but it puts "is this single use?" and "did this write carry a TTL?" back into every call site, which is where the Python went wrong. With `TakeSession`/`RedeemGrant` as the only way to see a record, the single-use rule is the port's signature, and the mutation that breaks it has one place to be made and one test that catches it.

**Also rejected: Postgres for sessions and codes.** A row with a unique constraint would give the same single use, but the contracts keep Postgres for job coordination, the records live 5 minutes, and both runtimes must share them during a ramp. Redis `GETDEL` (Redis 6.2+) gives the atomicity that is needed.

**HTTP client.** `platform/httpx` sends JSON bodies only; the two provider token endpoints take form bodies. The adapter therefore owns one `net/http` client (keep-alive off, `safehttp.PublicDial`, typed faults with no remote text) and uses it for all three hosts. Request `requests/httpx-form-post.md` asks for a form request in `httpx` so the adapter can drop it.

**Signer.** `Minter` is implemented in `oauthproviders` from a service-account JSON key (`SERVICE_ACCOUNT_JSON`) and tested with a key generated in the test. A keyless deployment (IAM `signBlob`) is a second implementation of the same port, not built here: without a key the mount file wires a minter that always fails, and a token request that asks for a custom token answers Python's 502 with reason `mint_unavailable`. No IAM change is assumed.

**Requests filed with this note:** `httpx-form-post`, `referral-claim-port`, `harness-redis-after` (a `redis_after` section in `then`, so A3 and the TTL can be asserted by a parity case), `harness-signed-effects` (a normalisation for the ES256 client secret, whose signature is random on both sides), `rate-limit-policy` (the four unlisted routes have no limit in Python; a per-address limit is the captain's to choose), `apix-raw-body` (how a handler receives a form body and sends a non-JSON one), `identity-bearer` (the token source for the display-name update, which Python authorises with application default credentials), `parityd-registration` (the kit file this unit cannot add until `cmd/parityd` exists).

ETA: 7 h (note 1, rules 1.5, adapters 1.5, handlers and wiring 1.5, corpus and oracle documents 1.5).
