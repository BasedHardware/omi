DESIGN: one HTTP shell (`internal/platform/apix`) that every ported API unit mounts on, so authentication, the account-deletion gate, rate limits, deadlines, the error envelope, metrics and the request log line exist once and a route that does not state its policy cannot be served.

Lane `gp-01-apix`, Go port swarm wave 0. Product code read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551` (the brief was planned against `325ade58b06`; every `path:line` below is at `e9e08bd04a0`). Shapes follow the swarm contracts §2 to §5; where this note differs from them the difference is listed in [`requests/contracts-delta.md`](requests/contracts-delta.md).

## Python behaviour being replaced

There is no single Python shell. The behaviour is spread over the ASGI middleware stack, FastAPI dependencies and helpers called by hand:

| Concern | Python today |
| --- | --- |
| Middleware order | `backend/main.py:142-225`. Added in this order, so the last is outermost: CORS `:142`, `TimeoutMiddleware` `:201`, BYOK `:206`, Firestore tier `:210`, two route-specific metric middlewares `:211-212`, listen rollout `:213-214`, gzip `:223`, desktop proxy deadline `:225`. |
| Deadline | `backend/utils/other/timeout.py:102-161`. Timeout is the per-path value, else the per-method env value, else `HTTP_DEFAULT_TIMEOUT` (120 s) (`:127-130`, `main.py:169-199`). On expiry the response is `504` with an empty body and no content type (`timeout.py:158`). The timer wraps the whole request, including authentication. |
| Clock-skew refusal | `timeout.py:105-123`: when `x-request-start-time` parses as a float and the request is older than `HTTP_MAXIMUM_AGE_SECONDS + HTTP_CLOCK_SKEW_ALLOWANCE` (300 + 300 s), `408` with `{"error":"clock_skew","message":…,"server_time":…,"client_time":…,"skew_seconds":…,"hint":…}`. An unparsable header is ignored, and so is `nan` or an infinity (for `-inf` Python builds the 408, its JSON encoder refuses the infinite number inside the same `try`, and the request proceeds). `float()` accepts digit-group underscores (`1_0`), and so does Go. Checked before authentication. |
| Firebase user auth | `backend/utils/other/endpoints.py:312-409` (`get_current_user_uid`), variants `:216` (deletion status), `:298` (read-only), `:412` (no BYOK). Missing header: `401 "Authorization header not found"` (`:347`). Header that is not two space-separated parts: `401 "Invalid authorization token"` (`:349`). Key of another family: `401` with the family text (`:352-354`). Invalid token: `401 "Invalid authorization token"` (`:358-360`). `backend/dependencies.py:65-89` is a second Firebase path with `401 "Not authenticated"` / `"Invalid authentication credentials"`. |
| Admin impersonation form | `endpoints.py:170-188`: a bearer token `<ADMIN_KEY><uid>` with a non-empty uid, compared in constant time, authenticates as that uid when `ADMIN_KEY` is set and `ADMIN_KEY_AUTH_ENABLED` is not `false`. |
| Admin key | `backend/utils/admin_key.py:7-14`, called from 20 sites in 9 routers. Header `secret-key` answers `403 "You are not authorized to perform this action"` (for example `routers/announcements.py:213-215`); header `X-Admin-Key` answers `403 "Invalid admin key"` (for example `routers/fair_use_admin.py:112-118`). |
| Internal OIDC | `backend/utils/cloud_tasks.py:745-776`: `403 "Task dispatch not configured on this service"` when audience or invoker is unset, `403 "Missing bearer token"`, `403 "Invalid OIDC token"`, `403 "Unexpected token identity"` when `email` is not the invoker or `email_verified` is false. |
| Account-deletion gate | `endpoints.py:121-134` (`enforce_account_deletion_http_access`), called inside every user-auth dependency (`:305`, `:361`, `:441`; `dependencies.py:84,118`). Status comes from `account_deletions/{uid}.wipe_status` (`backend/database/account_deletion_marker.py:29-34,96-111`), normalised by `backend/database/account_deletion_policy.py:78-84`, and blocks unless it is `cancelled` or `billing_failed` (`:11,87-89`). Blocked: `403` with `{"detail":{"code":"account_pending_deletion" or "account_deletion_in_progress","status":<status>,"retryable":false}}` (`endpoints.py:126-134`). Marker unreadable: `503 {"detail":{"code":"account_deletion_state_unavailable","retryable":true}}` (`:103-118`). |
| Routes the gate lets through | `backend/routers/account_deletion.py`: `GET /v1/users/deletion-status` `:77-79` and `POST /v1/users/restore-account` `:88-90` authenticate with `get_current_user_uid_for_deletion_status` (`endpoints.py:216-243`), which never calls the gate. `DELETE /v1/users/delete-account` `:52-62` uses the same dependency and then calls the gate by hand with `allow_grace_erase_now=request.erase_now`, which lets a `pending_deletion` account through only when the body asks for erase-now (`endpoints.py:124-125`). |
| Erased account | `main.py:123-125`: `410 {"detail":"Account has been erased."}` when a handler raises `ErasedAccountMutationRefused`. The only raise is `backend/database/batch_account_authority.py:103-104`: a privacy writer asked to create `users/{uid}` when the document is absent and the owner's privacy record is `blocked`. The HTTP gate itself never answers 410: a marker left at `completed` is a blocking status and answers the 403 above with `"status":"completed"`. |
| Rate limit | `endpoints.py:754-791` (`_enforce_rate_limit`), wrapped as a dependency at `:822-849` and `:852-875`. One Lua call per request (`backend/database/redis_db.py:1141-1154,1210-1231`), key `rl:{policy}:{key}`, limits from `backend/utils/rate_limit_config.py:95,342-353`. Refused: `429 "Rate limit exceeded. Try again in {retry_after}s."` with `X-RateLimit-Limit`, `X-RateLimit-Remaining: 0`, `Retry-After` (`endpoints.py:782-790`). Redis error: allowed, or `503 "Rate limiter unavailable"` when the caller passed `fail_closed` (`:770-777`). Shadow mode (`RATE_LIMIT_SHADOW_MODE=true`) logs and allows (`:780-782`). |
| IP rate limit | `endpoints.py:685-751` (`rate_limit_dependency`): a counter in a process-local dictionary keyed `rate_limit:{endpoint}:{ip}`, `429 "Too Many Requests"`. Four call sites in three routers. |
| Validation errors | FastAPI 0.121 / pydantic 2.11 (`backend/requirements.txt:45,167`): `422 {"detail":[{"type","loc","msg","input"}]}`; an undecodable JSON body is also `422`, type `json_invalid`, `loc ["body", <offset>]`. Unknown path `404 {"detail":"Not Found"}`; known path, other method `405 {"detail":"Method Not Allowed"}` with `Allow`. An unhandled exception is `500` with the plain-text body `Internal Server Error`. (Measured by running FastAPI's test client in the lane's `backend/.venv`; no network.) |
| CORS | `main.py:139-163`: explicit origins from `CORS_ALLOWED_ORIGINS`, never `*`, no credentials, eleven exposed headers. |

Could not read: every production value (`HTTP_*_TIMEOUT`, `RATE_LIMIT_BOOST`, `RATE_LIMIT_BOOST_EXEMPT`, `RATE_LIMIT_SHADOW_MODE`, `ADMIN_KEY_AUTH_ENABLED`, `CORS_ALLOWED_ORIGINS`, `DIRECTORY_ROUTING_MODE`, the cutover and marker-cache levers). The lane has no production access. The defaults in the Python source are what the Go defaults reproduce; the binary's configuration decides the rest.

## Reads

| What | Where | When |
| --- | --- | --- |
| `account_deletions/{uid}` (Firestore, one document) | `internal/adapters/apigate` through `docstore.Store.ReadDeletionMarker` | once per request whose principal has a tenant and whose route is `GateEnforced`; once more when an adapter returns `docstore.ErrOwnerDeleting` |
| Google's OIDC certificates | `google.golang.org/api/idtoken`, cached by that library | `AuthInternalOIDC` routes |
| `backend/route_policy_manifest.yaml`, `backend/database/redis_db.py` | `apitest`, tests only | `CheckPolicies`, the Lua drift test |

## Writes

| What | Where | When |
| --- | --- | --- |
| Redis `rl:{policy}:{key}`: `INCR`, `EXPIRE` (one `EVAL`, the Python script byte for byte) | `internal/adapters/apiratelimit` through `redisx.Client.Do` | once per request on a route whose `Policy.RateLimit` names a policy |

The shell writes nothing else. It makes no external call besides the certificate fetch above.

## Cost per unit

Per request, shell only (the handler's own cost is its unit's):

| | Python today | Go |
| --- | --- | --- |
| Deletion marker | 1 Firestore read, or 0 on a hit of the Redis-fenced marker cache when its lever is on (`account_deletion_marker.py:37-66`; default off, `backend/database/fsr_read_cache.py:1`) | 1 Firestore read on a gated route. No cache: see Implicit state |
| Rate limit | 1 Redis script call on a limited route | 1 Redis script call on a limited route |
| Auth-dependency side effects (`endpoints.py:372-407`: platform and device records, locked-content recovery, rollout cohorts) | up to several Firestore reads and writes per request | 0 in the shell: not ported here, see Departures A4 |
| Readiness | none: Python's health route reads nothing | 1 Firestore read of `account_deletions/apix-readiness-probe` (a document that does not exist) and 1 Redis `PING` per `/readyz` probe per replica, when the binary registers `apigate.Gate.Ready` and `apiratelimit.Limiter.Ready`. At one probe every 10 s that is 8,640 reads a day per replica |
| Paid calls | 0 | 0 |

Every tenant read or write a handler makes through `docstore.Fenced` / `FencedRead` reads the marker again inside its own transaction, so a gated Go request that touches tenant data reads the marker twice. The first read is the cheap early refusal with the Python body; the second is the protection.

## The production number that would prove it

`omi_api_requests_total{reason}`: the share of requests with reason `unknown` or `panic` is zero, and `gate_unavailable` and `limiter_unavailable` stay at zero outside a Firestore or Redis incident. For cost: Firestore document reads on `account_deletions` per API request (the `docstore.Accounting` read counter for collection `account_deletions` divided by `sum(omi_api_requests_total)`), expected at most 2 and compared with Python's rate from its `firestore_read_metrics` site `USER_DELETION_WIPE_STATUS`. Not fetched.

## Implicit state

- **Per-request state** lives in one unexported `call` value made after authentication and dropped when the handler returns. It implements `docstore.Live`; archcheck (captain) forbids storing or capturing it.
- **The deletion-gate read is not the protection.** Between the gate read and a handler's write the marker can appear. What refuses the write is the marker read inside `docstore.Fenced`'s transaction. The gate is an early exit that carries Python's response body. Tested: `TestGateReadThenDeletionStartsFencedWriteIsRefused`.
- **The gate read has its own bound.** `apigate.New` takes a required read timeout. The Firestore client retries an unreachable backend until its context ends, so without the bound the request would end at its route deadline with `504`; with it the answer is the `503` of the "marker unreadable" row. Python's read (`backend/database/privacy_check_metrics.py:675-691`, called without a read budget) is bounded by the Firestore client's default. Tested: `TestStatusReturnsAnErrorWhenTheMarkerCannotBeRead`.
- **No marker cache.** Python can serve the marker from a Redis cache with writer-generation fences. Go has no process-local or shared cache in wave 0: a cached "absent" would be exactly "absence of a record treated as proof". If the read cost matters, the request is a cache keyed and fenced the way Python's is, argued in its own note.
- **Rate counters** live only in Redis, in Python's keys. The shell holds no counter in memory, so two replicas, and Python beside Go during a ramp, count one budget.
- **Rate-limit knobs** (`Boost`, `BoostExempt`, `Shadow`) are typed fields of `apiratelimit.Config`, read once by the binary. A zero `Boost` is refused as an unset field (Python reads `RATE_LIMIT_BOOST=0` as one request per window; in Go that is spelled as a small positive boost). Python reads the same three from the environment at import (`rate_limit_config.py:47-48,85`).
- **Limits are stated on the route** (`RateLimit.Max`, `RateLimit.Window`), not in a shared table. `Mount` refuses two routes that name one policy with different numbers, because they share one counter.
- **Deadlines** are a context deadline armed before authentication. The timeout per class is a typed `Config.Timeouts` entry; a class with no entry does not mount.
- **Request id** is 16 random bytes made by the shell per request. It is in the log line and in `Call.Operation`; it is not taken from, or echoed to, the client.
- **Drain** is the only server-wide mutable state: two flags. `draining` is set when the serve context ends and read by `/readyz`. `stopped` is set when `Config.ShutdownTimeout` elapses with requests still running; from then every `Call.Err()` is non-nil and a request that returns is answered `503` with `Retry-After: 1`, reason `shutdown`.
- **Limiter fallbacks are counted.** A limited route that serves a request the limiter did not clear (Redis down on an `OutageAllow` route, or a refusal in shadow mode) increments `omi_api_limiter_fallback_total{unit,outcome}` with outcome `outage_allowed` or `shadow_refusal`. Python logs these (`endpoints.py:771,780`); Go counts them.
- **A streamed response can get its own `Call`.** `Output.StreamWithCall` receives a `Call` valid for the stream's lifetime (bounded by `Config.StreamMax`), because the handler's `Call` ends when the handler returns. `Output.Stream`, without a `Call`, is for a stream that does not leave the process.
- **Certificates** for OIDC are cached inside `idtoken`; a fetch failure is a refusal (`403`, as Python), never an acceptance.
- **Clock**: the skew check and the duration use the injected `clock.Clock`. The context deadline itself uses the runtime timer; tests use short class timeouts.
- **Order of side effects**: the limiter increments before the handler runs, as Python's dependency does. A request refused later (handler error) still spent a slot. Same as Python.

## Crash and race table

| Step | What is durable | Who finishes | What a retry sees | What a concurrent account deletion sees |
| --- | --- | --- | --- | --- |
| Before authentication (request id, body read, skew check) | nothing | nobody | a fresh request | nothing |
| After the gate read, before the handler's write: deletion starts | nothing from this request | nobody | `403` from the gate | the handler's `docstore.Fenced` transaction reads the marker and returns `ErrOwnerDeleting`; the shell re-reads the marker and answers the gate response. No write lands (`TestGateReadThenDeletionStartsFencedWriteIsRefused`) |
| After the limiter increment, before the handler | one counted slot in Redis | the key's TTL | the next count | the deletion executor is unaffected: a rate counter is never custody (`contracts §6`) |
| Limiter Redis is down | nothing | nobody | allowed when the route is `OutageAllow` (Python `fail_open`, `endpoints.py:777`), `503 "Rate limiter unavailable"` when `OutageRefuse` (`:772-776`); the refusal is counted with reason `limiter_unavailable`; the request served without clearance is counted in `omi_api_limiter_fallback_total{outcome="outage_allowed"}`, so a fail-open path is never silent | unaffected |
| Marker cannot be read | nothing | nobody | `503` `account_deletion_state_unavailable`, reason `gate_unavailable`. Never "allowed" (`endpoints.py:103-118`) | the deletion proceeds; the request did no work |
| Client disconnects mid-handler | whatever the handler committed before `call.Err()` turned non-nil | the client's retry | a fenced transaction that had not committed commits nothing (`docstore.Fenced` checks `live.Err()` before commit); the request is counted `client_closed` (status class `4xx`, 499) | as the row above: the fence |
| SIGTERM with requests in flight | committed writes | in-flight handlers, until `Config.ShutdownTimeout` | `/readyz` answers 503 at once and for `Config.DrainDelay` the listener still accepts; then `Shutdown` stops accepting and waits; at the timeout every in-flight `call.Err()` turns non-nil and uncommitted fenced writes commit nothing; `Serve` returns an error naming the elapsed deadline | the fence |
| Handler panics | writes committed before the panic | the client's retry | `500 {"detail":"Internal Server Error"}`, reason `panic`, the stack logged once without the panic value; the process keeps serving. If a stream had started, the connection is aborted | the fence |
| Deadline passes mid-handler | writes committed before it | the client's retry | `504` empty body when the handler returns an error; the handler's own result when it returns success (Departure A1) | the fence |
| Process dies after the handler's commit, before the response | the commit | the client's retry | the unit's idempotency, keyed by `call.Operation` when the client sent `Idempotency-Key` | the fence |
| Two replicas mount different limits for one policy | the shared counter | n/a | each replica enforces its own maximum on the shared count; `Mount` refuses the disagreement inside one binary, `apitest.CheckPolicies` against Python | n/a |

## The fixed mappings (contracts §4), settled

| Condition | Status | Body | Header | Reason | Python |
| --- | --- | --- | --- | --- | --- |
| Marker blocks, status `pending_deletion` | 403 | `{"detail":{"code":"account_pending_deletion","status":"pending_deletion","retryable":false}}` | | `account_deleting` | `endpoints.py:126-134` |
| Marker blocks, any other status (including `completed`, and `__invalid_account_deletion_status__` for a marker with no usable status) | 403 | `{"detail":{"code":"account_deletion_in_progress","status":<status>,"retryable":false}}` | | `account_deleting` | `endpoints.py:126-134`, `account_deletion_policy.py:78-84` |
| Marker unreadable | 503 | `{"detail":{"code":"account_deletion_state_unavailable","retryable":true}}` | | `gate_unavailable` | `endpoints.py:103-118` |
| `docstore.ErrOwnerDeleting` from an adapter | the gate's response for the marker as re-read now; `503` as the row above when the re-read fails or no longer blocks | | | `account_deleting` / `gate_unavailable` | no single Python equivalent: about 553 hand-written checks |
| An adapter returns `apix.ErrAccountErased` | 410 | `{"detail":"Account has been erased."}` | | `account_erased` | `main.py:123-125` |
| No `Authorization` header (user classes) | 401 | `{"detail":"Authorization header not found"}` | | `unauthenticated` | `endpoints.py:346-347` |
| Malformed or refused bearer (user classes) | 401 | `{"detail":"Invalid authorization token"}` | | `unauthenticated` | `endpoints.py:348-360` |
| Admin key missing or wrong | 403 | `{"detail":"Invalid admin key"}` when `X-Admin-Key` was sent, else `{"detail":"You are not authorized to perform this action"}` | | `forbidden` | `routers/fair_use_admin.py:117-118`, `routers/announcements.py:213-215` |
| Internal OIDC refused | 403 | the four details at `cloud_tasks.py:756,760,768,771` | | `forbidden` | `cloud_tasks.py:745-776` |
| Rate limited | 429 | `{"detail":"Rate limit exceeded. Try again in {n}s."}` | `Retry-After: n`, `X-RateLimit-Limit`, `X-RateLimit-Remaining: 0` | `rate_limited` | `endpoints.py:782-790` |
| Limiter down, `OutageRefuse` | 503 | `{"detail":"Rate limiter unavailable"}` | | `limiter_unavailable` | `endpoints.py:772-776` |
| Body over `Policy.MaxBodyBytes` | 413 | `{"detail":"Request body too large"}` | | `body_too_large` | none: Departure D9 |
| Undecodable JSON | 422 | `{"detail":[{"type":"json_invalid","loc":["body",<offset>],"msg":"JSON decode error","input":{}}]}` | | `bad_json` | FastAPI; the contracts say 400, see the delta file |
| Failed validation | 422 | `{"detail":[{"type","loc","msg","input"}]}` | | `invalid_request` | FastAPI |
| Deadline exceeded | 504 | empty | | `deadline` | `timeout.py:158` |
| Clock skew | 408 | `{"error":"clock_skew","message":…,"server_time":…,"client_time":…,"skew_seconds":…,"hint":…}` | | `clock_skew` | `timeout.py:113-123` |
| No such route / method | 404 `{"detail":"Not Found"}` / 405 `{"detail":"Method Not Allowed"}` with `Allow` | | | `no_route` / `method_not_allowed` | Starlette |
| The shutdown grace ended while the request ran | 503 | `{"detail":"Service temporarily unavailable. Try again shortly."}` | `Retry-After: 1` | `shutdown` | none: Python's worker is killed at the grace end |
| A per-uid limit and no tenant / a per-key limit and no key identity | 401 `{"detail":"Authenticated subject missing"}` / 403 `{"detail":"Missing API key identity"}` | | | `unauthenticated` / `forbidden` | `endpoints.py:796-805` |
| The client left | nothing is written; recorded as 499 | | | `client_closed` | none: Departure A2 |
| Any other error | 500 | `{"detail":"Internal Server Error"}` | | `unknown` | Python sends the same words as plain text |

## How a unit declares the gate in `Policy`

`Policy.Deletion` is a closed type, required on every route:

- `GateEnforced`: the default for every route whose principal has a tenant. A blocking marker answers the 403 above before the handler runs.
- `GateOpen`: the handler runs for a deleting account. Only the routes Python serves through `get_current_user_uid_for_deletion_status` declare it: deletion status, restore, and delete-account (whose handler applies the erase-now rule itself, as `routers/account_deletion.py:62` does). `Mount` refuses `GateOpen` on a route whose `DataDomain` is not `auth`, so the exemption cannot spread by copy and paste.
- `GateNone`: the route has no tenant (`AuthNone`, admin key, internal OIDC). `Mount` refuses it on a route that accepts a tenant-bearing class, and refuses the other two on a route that accepts none.

## Request fences

`Config.Fences` lists fences in execution order. At `Mount`, each fence's
`For(method, pattern, policy)` selects an `Admit` function for a route. A nil
function skips the route, and an error refuses the whole unit. `Policy.BYOK`
defaults to `BYOKValidate`. The BYOK fence checks whether a route can use
`BYOKRecovery` at mount time.

Admission runs the selected fences after authentication and the deletion gate,
before the limiter and handler. Each fence sees the accepting principal and
the authenticator's request view, including all header values in their original
bytes and a nil body. A refusal stops admission before a rate slot is spent.
BYOK refusals use the shell reasons `byok_key_missing` and `byok_key_mismatch`.

Fences may change only `Principal.Keys`. It holds sorted validated provider
names and is nil when there are none. If a fence changes the tenant, auth class,
scopes, rate key, or any other principal field, the shell returns HTTP 500 and
records reason `unknown`. Later fences and the handler receive the validated
names through the principal. Tests can configure fences through
`apitest.Deps.Fences` or supply validated names to `apitest.CallForTest`.

## Rate-limit algorithm and Redis layout

Byte-compatible with Python, because both runtimes will share counters during a ramp.

- Key: `rl:{policy}:{key}` (`redis_db.py:1222`). `policy` is `RateLimit.Name`. `key` is, by `RateLimit.Subject`: the principal's tenant for `SubjectUID` (`endpoints.py:838`); `Principal.RateKey` for `SubjectAPIKey` and `SubjectAppKey`, which the key authenticator fills with Python's string (`{prefix}:{uid}:{app_id or 'unknown_app'}:{key_id}` at `endpoints.py:819`, `app:{app_id}:key:{key_id}` at `:800`); the client address for `SubjectIP`. `SubjectCustom` is not enforced by the shell: the unit calls its own limiter port with the key Python builds inline.
- Script: the text of `_RATE_LIMIT_LUA` (`redis_db.py:1141-1154`), sent with `EVAL`: `INCR`; `EXPIRE window` when the count is 1; read `TTL`; when the key has no TTL, `EXPIRE window` again and report `window`. A fixed window that starts at the first request, counts refused requests too, and heals a key that lost its expiry. A Go test compares the Go constant with the Python source.
- Arithmetic (`rules.Decide`): `allowed = count <= max`; `remaining = max(0, max - count)`; `retry_after = max(0, ttl)` when refused, else 0 (`redis_db.py:1228-1231`).
- Effective maximum (`rules.EffectiveMax`): `max(1, int(base * boost))`, or `base` when the policy is boost-exempt (`rate_limit_config.py:349-353`).
- Shadow: when `Config.Shadow`, a refusal is counted and allowed (`endpoints.py:780-782`).
- Outage: `RateLimit.Outage` is `OutageAllow` (manifest `fail_open`) or `OutageRefuse` (`fail_closed`).

## How `Call.Operation` is derived

`Operation(name)` is the first 32 hex characters of `SHA-256` over a length-prefixed encoding of: the literal `apix-operation/v1`, the tenant, the unit name, the method and pattern, the source, the source value, and `name`. The source is `idempotency-key` with the trimmed `Idempotency-Key` header when the client sent a non-empty one, else `request` with the shell's request id. The pure part (`rules.OperationMaterial`) builds the bytes; `apix` hashes them, because a rules package may not import `crypto`.

So: the same client key on the same route for the same tenant yields the same id on every retry and every replica; two tenants, two routes or two steps never share one; and with no client key each request is its own operation, which is what Python does today.

## Departures from Python

Shared departures the shell asserts (contracts §11), each as a Go test in `apix`:

| Id | Python | Go | Why | Asserted by |
| --- | --- | --- | --- | --- |
| D3 closed-reasons | free-form details; an unhandled exception is an unlabelled 500 | every response has a declared reason; an unclassified error is `500`, reason `unknown`, counted once; a unit with a malformed reason set does not mount; an emitted reason the unit did not declare is counted `unknown` | `unknown > 0` is one alert for every unit | `TestD3InjectedAdapterFaultIsUnknownCountedOnce`, `TestD3UndeclaredReasonIsServedAndCountedUnknown`, `TestD3MountRefusesUndeclaredReasons` |
| D4 policy-or-no-mount | 470 routes have no policy entry | a route with a zero or partial `Policy`, or an auth class with no authenticator, does not mount | the policy is the route | `TestD4MountRefusesZeroPolicy`, `TestCheckPoliciesAgainstTheManifest` |
| D6 nothing-sensitive-in-logs | handlers log uids freely (`endpoints.py:187`) | one shell line with a salted tenant hash | pattern 8 | `TestD6LogLineCarriesNoUID`, `TestScanLogsFailsOnAFixtureUID` |
| D9 bounded-everything | env plus a per-path map; body limits vary | `Policy.Timeout` and `Policy.MaxBodyBytes` are required | no unbounded route | `TestD9MountRefusesZeroBodyBound`, `TestBodyOverTheBoundIs413` |
| D10 config-read-once | env read at import and per call | `apix`, `apigate` and `apiratelimit` take typed config values and read no environment | one declarative list | `TestD10ShellReadsNoEnvironment` |

Departures specific to the shell:

| Id | Python | Go | Why | Asserted by |
| --- | --- | --- | --- | --- |
| A1 truthful late result | at the timeout the client gets `504` while a threadpool handler keeps running and may still commit (`timeout.py:154-158`) | the handler runs on the request goroutine under a deadline its ports observe; an error after the deadline is `504`; a success is returned as the success it is | a 504 never hides a committed write, and no work outlives the request (D2) | `TestA1DeadlineErrorIs504AndLateSuccessIsServed` |
| A2 disconnect cancels | a disconnected client's handler runs to completion | the call is cancelled; an uncommitted fenced write commits nothing; counted `client_closed` | no paid or stored work for a caller who left | `TestA2ClientDisconnectCancelsTheCall` |
| A3 shared IP counter | `rate_limit_dependency` counts per process (`endpoints.py:685-751`) | `SubjectIP` counts in Redis under `rl:{policy}:{ip}` with the standard 429 | one budget across replicas | `TestA3IPSubjectCountsInTheSharedLimiter` |
| A4 authentication does no work | the user-auth dependency also records platform and device, recovers locked content and loads cohorts (`endpoints.py:372-407`) | an `Authenticator` only identifies; those effects are unit behaviour or not ported | reads stay reads; a GET cannot write | `TestA4AuthenticationReceivesNoBodyAndWritesNothing` |
| A5 missing admin header | a required `Header(...)` that is absent is FastAPI's 422 | `403` with the admin detail | one admin mechanism, one refusal | `TestA5MissingAdminKeyIs403` |
| A6 JSON 500 | plain-text `Internal Server Error` | `{"detail":"Internal Server Error"}` (contracts §4) | one envelope | `TestD3InjectedAdapterFaultIsUnknownCountedOnce` |
| A7 no implicit HEAD | Starlette answers 405 to `HEAD` on a `GET` route; Go's mux would serve it | `405`, as Python | parity kept on purpose, listed because the Go default differs | `TestA7HeadOnAGetRouteIs405` |
| A8 full `Allow` | for a path that two routes serve under different methods, Starlette's 405 names only the first matching route's methods in `Allow` | `Allow` lists every method the path accepts, sorted | RFC 9110 section 15.5.6; a client can trust the header | `TestA8AllowListsEveryMethodThePathAccepts` |
| A9 `json_invalid` without decoder text | the 422 for undecodable JSON carries `ctx.error`, the Python decoder's own message, and `loc` is Python's byte offset | no `ctx`; `loc` is the offset the unit's decoder reports | Python's decoder messages have no Go equivalent; `type`, `msg` and `input` are the same | `TestA9BadJSONIsFastAPIs422WithoutTheDecoderText` |

## Subtract: what the shell does not port, with the evidence

| Python | Why not here |
| --- | --- |
| `LOCAL_DEVELOPMENT` mode's fixed test uid (`endpoints.py:194-212`) | a test-harness path that the Python source keeps inert whenever a real credential is configured; Go has no such mode, and tests use the admin-key form instead |
| `dependencies.py:65-89` second Firebase path with its own 401 texts | the unit that mounts those routes sets the detail through its authenticator; one verifier (`firebaseauth`) |
| Websocket auth and close codes (`endpoints.py:468-682`) | the listen edge is frozen for the swarm (`internal/stream/listen`) |
| `rate_limit_custom` process dictionary (`endpoints.py:685-742`) | replaced by A3 |
| `reserve_rate_limit_slot` / `release_rate_limit` (`redis_db.py:1160-1263`) | a refundable reservation is a unit port (proactive LLM), not a route policy; not in wave 0 |
| `SyncUploadMetricsMiddleware`, `ExternalListMetricsMiddleware` (`main.py:211-212`) | replaced by the shell's four metrics (`omi_api_requests_total`, `omi_api_request_seconds`, `omi_api_inflight`, `omi_api_limiter_fallback_total`) |
| `ListenRolloutMiddleware` (`main.py:213-214`) | listen is frozen |
| `FirestoreTierMiddleware` (`main.py:210`) | read attribution is `docstore.Accounting`'s job in Go |

Not dead, and not ported in this lane (each is listed again in the report):
- **gzip** of buffered JSON (`main.py:221-223`): transparent to correctness; not built.
- **BYOK header validation** (`main.py:206`, `endpoints.py:398`) uses the request fence port described above. The auth-fences lane owns the adapter. **Account cutover fencing** (`endpoints.py:246-261`) and **directory plane resolution** (`endpoints.py:57-68`) are startup checks owned by `apid`.
- **Desktop proxy deadline** (`main.py:225`): the desktop proxy unit's.

## Decision

Two shapes were considered.

**A. Middleware chain.** Each concern is an `http.Handler` wrapper (`recover(auth(gate(limit(h))))`), units receive `http.Request`. This is what `cmd/workerd` grew into: every binary composes its own chain, and nothing stops a route from being registered on the mux without one of the wrappers. It also puts `net/http` in every family.

**B. One pipeline, policy as data (chosen).** A route is a value (`Route{Method, Pattern, Policy, Handle}`); the only way to serve it is `Server.Mount`, which validates the whole `Policy` and builds one handler that runs the fixed order. Units see `Input`, `Output` and `Call`, never `net/http`. The order cannot be rearranged per route, and a missing step is a `Mount` error, not a review comment. The cost is that an unusual route (a signed link, a body the handler must stream in) needs a shape the pipeline knows: `Route.Verify` for signed tokens, `Output.Stream` for streamed responses. Streamed request bodies are not supported in wave 0.

Layout:

```
internal/platform/apix/
  types.go      Call, Principal, Route, HandlerFunc, Input, Output, StreamWriter, Unit, Typed
  policy.go     Policy and its closed types (AuthClass, RateLimit, TimeoutClass, Surface, DataDomain, DeletionGate)
  errors.go     Error, Reason, the shell's reasons, the 422 helpers
  ports.go      Authenticator, Gate, Fence, Limiter (what the binary fills in)
  auth_admin.go, auth_oidc.go   the two mechanisms that live in apix
  server.go, serve.go, mount.go, pipeline.go, admit.go, respond.go, metrics.go, call.go
  rules/        policy validation, error mapping, limiter arithmetic, operation material, log fields, gate decision, CORS
  apitest/      CallForTest, Handler, CheckPolicies (restricted YAML reader), ScanLogs, CheckSeries, CheckDepartures
internal/adapters/apigate/       Gate over docstore.ReadDeletionMarker
internal/adapters/apiratelimit/  Limiter over redisx (EVAL of Python's script)
```

Per-request order (contracts §2, with clarifications recorded in the delta file): CORS (a preflight has no route); route and method match; request id; panic recovery; clock-skew check; deadline armed; body read under the bound; authentication; deletion gate; request fences; rate limit; handler; error mapping; one metric observation and one log line.

`Route.Verify` receives the original body bytes for `AuthSignedToken` before the deletion
gate. The route decoder receives the same bytes after admission. Other authenticators
receive headers, path, and query. `BodyNone` skips the read, and a body over
`Policy.MaxBodyBytes` returns 413 before verification.

The binary supplies an `Authenticator` per class, a `Gate`, an ordered set of
`Fence` adapters, and a `Limiter`. `apix` imports `clock` and `docstore` (for
`ErrOwnerDeleting` and `Live`) from this module, plus Prometheus and `idtoken`.

ETA: 12 hours of lane work from this commit (stubs 1 h, rules 2 h, shell 4 h, adapters 1.5 h, `apitest` 2.5 h, departure tests and report 1 h).

### Optional Firebase audience

Set `OptionalFirebaseAudience: true` on the firmware latest route with
`Auth: []apix.AuthClass{apix.AuthNone}` and `Deletion: apix.GateNone`. When candidate releases
need an account, call `call.AudienceUID()`. It verifies the bearer once per
call using the Firebase authenticator. Missing, invalid, and unverifiable
credentials select the anonymous audience. The verified UID is available only
for audience selection. Tenant authorization still requires a tenant-bearing
policy and the usual deletion fence.

## Round 8 request decisions

| Request | Shell contract and follow-up |
| --- | --- |
| Edge encoded slash | The mux treats an encoded slash as a path separator after one decode. An unmatched path returns the shared 404 before authentication, the gate or the limiter. A literal percent escape is still part of the ID. The static-map E4 replay expectation belongs to the Captain. |
| Edge repeated headers | Use `Input.HeaderValues` and require exactly one value. `Input.Header` keeps first-value semantics for existing callers. |
| Edge, updates and telemetry served responses | `Output.Raw` writes complete bytes with length. `Output.Reason` records a declared reason. Admin impersonation retains its audit reason. |
| Telemetry HTML and folders plain-text errors | `Error.Raw` writes the body verbatim, including for signed-link verifier refusals. Unit owners set the content type and opt into the raw field. |
| Telemetry admin denials (2–3) | Keep the shared key comparison and denial policy. Per-route credential headers and denial bodies are deferred pending the Captain's replay decision. |
| Telemetry body caps and custom rate limits (4–5) | Keep handler-owned contract caps and 413 bodies under the shell's outer safety bound. `SubjectCustom` leaves enforcement entirely to the unit, including timing and Retry-After. The manifest checker still compares declared subjects literally. Mapping a custom limiter to a manifest subject requires an explicit subject contract. |
| Telemetry signed links and JSON (6, 9) | `AuthSignedToken` with `GateNone` is supported for a verifier without tenant authority. Its refusal can carry raw bytes and a declared reason. Keep A9 for the Python decoder's message and use the unit's offset. |
| Telemetry feedback and policy review (7, 10) | The Python manifest correction and review of legacy route policies stay with the owning lanes. |
| Updates optional audience | Use the existing `OptionalFirebaseAudience` policy with `AuthNone` and `GateNone`. Call `AudienceUID` only when the release candidates need it. The updates owner must migrate the legacy mixed auth declaration. |
| Action-items callbacks and folders wiring | Callback capability checks, registration and shared storage or view ports belong to their respective owners. |
