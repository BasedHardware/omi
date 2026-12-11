DESIGN: G1 (account cutover) and G2 (directory plane) close by an `apid` startup refusal, because each is a pure environment switch that is off in production. G3 (BYOK enrolment) is per-user Firestore state keyed by request headers with no switch, so it ships as a live `Fence` adapter. That adapter is Slice 1 of this lane and the prerequisite `gp-27` Slices 2–3 consume.

# auth-fences: the three fences inside Python's user-auth dependency

Unit `auth-fences`. Lane `gp-33-auth-fences`. Adapter `internal/adapters/authfences`. Base `go-port/integration`
`08132ca50cdc`. Python is cited at `main` `a09850cd62d`. Inputs: the captain's answer
(`integration/answers/apix-auth-fences.md`), the `apix` request (`apix/requests/auth-fences.md`), `gp-28` G1
(`lane/gp-28-account-lifecycle` `ee250520f934`, `account-lifecycle/DESIGN.md` §2 G1, which passed review as DESIGN OK), and `gp-27`
(`lane/gp-27-entitlements` `bbbec199fe31`, `entitlements/DESIGN.md`).

SECURITY-FINDING: count=4 (redacted — see private tracker SCA-8351)

## 1. Verdict

| Fence | Python switch | Dynamic per-user or per-request state that can turn it on | Production evidence (`ro-prod`, read 2026-12-11T06:21Z, no user data) | Go answer |
| --- | --- | --- | --- | --- |
| G1 cutover | env `ACCOUNT_CUTOVER_ENFORCEMENT`, on iff value ∈ {1,true,on,yes} after strip+lower (`config/account_cutover.py:16-17`). | None. When the switch is off, `evaluate_account_cutover_access` returns before any Redis or Firestore read (`access.py:108-109`). Every auth lane checks the same function first (`endpoints.py:254`, `dependencies.py:51`, `mcp_server/auth.py:62`, WS `endpoints.py:567,601,673`). | `off` on all five Cloud Run backend services (`backend-p118351b-61730`, `backend-sync-p280743c-mux1`, `backend-integration-4d43231-48518859940-1`, `backend-projection-pump-69ba4fa-45432239458-1`, `backend-sync-backfill-p280743c-mux1`). Unset (meaning `off`) on `desktop-backend-118351bb3795-48663902266-1`. | **Startup fail-closed.** This is `gp-28` G1 option (a), unchanged. |
| G2 directory plane | env `DIRECTORY_ROUTING_MODE`. Off iff unset or exactly `off` (`config/directory_routing.py:9-22`). Any other value, including `""` and `OFF`, raises inside the `try` and becomes 503 on every user request (`endpoints.py:60-68`). | None. `routing_active()` is env-only (`database/directory/router.py:35,125-127`). The Postgres directory, Redis epoch and `runtime_percent` are read only after it returns true (`router.py:129-170`). | Zero `DIRECTORY_*`/plane/cell env vars on `backend-p118351b-61730` (`OMI_CUSTOMER_DATA_PROJECT=based-hardware`, `FIRESTORE_DATABASE_ID=omi-uc1`). **The other user-serving services are not yet read** ([request](requests/startup-fence-evidence.md)). | **Startup fail-closed.** |
| G3 BYOK enrolment | **None.** The middleware is installed unconditionally (`main.py:203,206`, `desktop_backend.py:13,154`). | Yes. It runs whenever a request carries a non-empty `X-BYOK-*` header, against `users/{uid}.byok` (`byok.py:191-215,239-296`, `database/users.py:380-413`). Desktop clients send the headers on every request (`byok.py:3-6`). | Nothing to read: there is no switch, and per-user enrolment is live product state. | **Live ported adapter**: `authfences.BYOK` behind `apix.Fence`. |

Rejected for G3: refusing every request that carries a BYOK header, or routing those requests to Python by header. The first
breaks every BYOK desktop user on Go routes. The second needs a header-aware router in front of `apid` that no lane owns. Both
still leave `gp-27` Slice 3 needing the pepper and the writer fence (§5).

## 2. Contract and ordering

### 2.1 Execution order

| Step | Python (`get_current_user_uid`, `endpoints.py:339-409`) | Go (`apix`) |
| --- | --- | --- |
| 0 | `BYOKMiddleware` validates BYOK for any HTTP request with a verifiable token, **before** the route's dependency (`byok.py:201-215`) | — |
| 1 | verify token (`:346-360`) | `authenticate` (`admit.go:25-51`) |
| 2 | deletion gate (`:361`) | `gate` (`admit.go:79-95`) |
| 3 | G1 cutover (`:362`) | not reached: refused at mount when on (§3) |
| 4 | G2 plane (`:363`) | not reached: refused at mount when on (§3) |
| 5 | registration writes (`:374-397`) | not a fence: `pilot` unit (`docs/ports/pilot/DESIGN.md:21`) |
| 6 | G3 in the dependency (`:401`) | **`authfences.BYOK` Admit** (new step: fences, in `Config.Fences` order) |
| 7 | locked-content recovery, cohorts (`:404-407`) | not a fence |
| 8 | rate limit (`with_rate_limit` wraps the uid dependency, `:838-847`) | `limit` (`admit.go:97-126`) |

A fence refusal spends no limiter slot, as in Python.

### 2.2 Auth-class matrix

Tenant-principal classes follow `gp-28` §2 G1: every class except `AuthNone`, `AuthInternalOIDC` and `AuthAdminKey`.

| `apix` class (`policy.go:47-70`) | Kind (`policy.go:85-97`) | Deletion gate | G1/G2 startup refusal | G3 BYOK Admit | Python lane |
| --- | --- | --- | --- | --- | --- |
| `AuthFirebaseUser` | tenant | per `Policy.Deletion` | refused when on | **runs** | `endpoints.py:312-409`, `:412-465` |
| `AuthAdminKeyUID` | tenant | per policy | refused | **runs** (the middleware's `verify_token` accepts the admin form, `endpoints.py:181-189`) | same dependency |
| `AuthDevAPIKey` | tenant | per policy | refused | skip (no Firebase token; the middleware's verify fails, so keys are cleared, `byok.py:216-223`) | `dependencies.py:275-307` |
| `AuthMCPKey` | tenant | per policy | refused | skip | `dependencies.py:94-178`, `mcp_server/auth.py:168-186` |
| `AuthMCPOAuth` | tenant | per policy | refused | skip | `mcp_server/auth.py:188-200` |
| `AuthSupportCaller` | either | per policy | refused (`gp-28` scope) | skip | — |
| `AuthSignedToken` | either | per policy | refused (`gp-28` scope) | skip | — |
| `AuthNone` | service | n/a | mounted | skip (D2) | — |
| `AuthInternalOIDC` | service | n/a | mounted | skip | — |
| `AuthAdminKey` | service | n/a | mounted | skip | — |

When a route lists more than one class, G3 runs only if the class that accepted is `AuthFirebaseUser` or `AuthAdminKeyUID`.

### 2.3 Refusals (HTTP)

Every body is `Content-Type: application/json`, and no fence adds a response header.

| Step | Status | Body | `apix` reason | Python |
| --- | --- | --- | --- | --- |
| Gate, pending | 403 | `{"detail":{"code":"account_pending_deletion","status":"pending_deletion","retryable":false}}` | existing | `endpoints.py:126-134` |
| Gate, other blocking | 403 | `{"detail":{"code":"account_deletion_in_progress","status":<s>,"retryable":false}}` | existing | same |
| Gate unreadable | 503 | `{"detail":{"code":"account_deletion_state_unavailable","retryable":true}}` | existing | `:112-118` |
| G1 | 503 / 403 / 426 | as `gp-28` §2 G1 table (`access.py:243-263`) | — (never served by Go) | `access.py:91-263` |
| G2 | 503 | `{"detail":{"code":"directory_routing_unavailable","retryable":true}}` | — (never served by Go) | `endpoints.py:64-68` |
| G3 missing | 403 | `{"detail":"BYOK key header missing for enrolled provider: <provider>"}` | `byok_key_missing` | `byok.py:283-284`, `:211-212`, `:317` |
| G3 mismatch | 403 | `{"detail":"BYOK key fingerprint mismatch for provider: <provider>"}` | `byok_key_mismatch` | `byok.py:289-293` |

`<provider>` is the stored map key: arbitrary text, never a header value. The detail never quotes a key or a fingerprint.

WebSocket codes are recorded for the WS lane only (`apix` mounts no WS route): deletion 4005, deletion unavailable 1013, cutover
4006, directory 1013, BYOK 4003 with reason = the message above (`endpoints.py:146-150,290-293,75,584-585`).

## 3. G1 and G2: startup refusal

`apid` reads two keys through `builder.Env`, so `-print-env` lists them under `apid`:

| Key | Go treats as off | Anything else |
| --- | --- | --- |
| `ACCOUNT_CUTOVER_ENFORCEMENT` | unset, or trimmed+lowercased ∈ {`""`,`off`,`0`,`false`,`no`} | on. A strict superset of Python's on-set: an ambiguous value such as `enabled` refuses in Go but is off in Python, which fails closed. |
| `DIRECTORY_ROUTING_MODE` | unset, or exactly `off` | on. Python answers 503 for all of these. |

When either is on, `authfences.Closed` refuses at `Mount` every route whose `Policy.Auth` lists any tenant-principal class. A refused
route is not registered. `-print-routes` prints it with `refused=cutover|directory`. `apid_fence_refused_routes{fence}` reports the
count, and every other route mounts. This is `gp-28` §2 G1 (a) and its case 19. G2 uses the same class set, which is a superset of
Python's G2 lanes and therefore fails closed. The Python exemptions (the always-reachable prefixes `access.py:29-37`,
also skipped by G2 at `endpoints.py:58`; the deletion-status dependency `endpoints.py:216-243`) are refused too, which also fails closed.
Zero reads ever.

The startup check only protects a Go process whose own environment carries the flag. Two rules close the gap between services:

1. **Flip order.** To enable: ramp every tenant-principal Go route to 0, then deploy `apid` with the flag on, read the serving revision's
   `apid_fence_refused_routes`, and only then deploy Python with the flag on. To disable, reverse the order.
2. **Release preflight.** A Go tenant-principal route takes traffic only while the serving revisions of `apid` and of every
   Python user-serving service render both keys off.

Both rules are in [`requests/startup-fence-evidence.md`](requests/startup-fence-evidence.md).

## 4. G3: the live adapter

### 4.1 Rule (pure, `internal/adapters/authfences/byokrules`)

Inputs: the five headers `x-byok-{openai,anthropic,gemini,openrouter,deepgram}` (`byok.py:99-105`), first value only, with empty
treated as absent (`:193-196`); the route's `BYOKMode`; the decoded `State`; `now`; and the pepper.

1. No non-empty header: admit with `Keys=nil`, and do not read state (`byok.py:252-256`).
2. `Active` = Python truthiness of `byok.active` (bool true, non-zero number, non-empty string/array/map, any timestamp). A
   missing document or field counts as inactive. `last_seen_at` must be a timestamp with `now − last_seen_at ≤ 604800 s`. The bound is
   inclusive, and a future timestamp counts as active (`byok.py:264-269`, `database/users.py:377`). Inactive: admit with `Keys=nil`
   (`byok.py:271-274`).
3. Active: for each stored `(provider, fp)` in ascending provider order (D3), the header must be present (else **missing**), and
   `fp` must equal `hex(HMAC-SHA256(pepper, hex(SHA-256(raw))))` or `hex(SHA-256(raw))`, compared in constant time (else
   **mismatch**). With the pepper unset, the HMAC form is the identity (`byok.py:38-61,278-294`). Success: `Keys` = the stored providers
   that validated. Extra headers are dropped. An empty stored map admits with `Keys=nil`.
4. Python raises (and the middleware clears the keys and continues, `byok.py:216-223`) when the state is not a map, `fingerprints`
   is not a map, or a stored `fp` is not an ASCII string. In each case Go admits with `Keys=nil` and counts `result=malformed`.
5. Refusal by mode. `BYOKValidate` (default, Python `get_current_user_uid*`) refuses with missing or mismatch. `BYOKRecovery` (exactly
   the five paths of `byok.py:112-120`) never refuses. On mismatch it admits with `Keys=nil`, and on match with the validated set
   (`byok.py:211-215`).

`Keys` holds provider names only. **Go never carries or exposes a raw BYOK key**: no Go route calls a provider with a user key.

### 4.2 Types

```go
package authfences

// Mode is what apid read at startup.
type Mode struct{ Cutover, Directory bool }
func ReadMode(env func(string) (string, bool)) Mode
// Closed refuses every tenant-principal route at Mount when m is on; nil fence otherwise.
func Closed(m Mode) apix.Fence

// State is users/{uid}.byok as read, before the rule.
type State struct {
    Active       bool              // Python truthiness
    LastSeen     time.Time
    HasLastSeen  bool              // false unless a Firestore timestamp
    Fingerprints map[string]string
    Malformed    bool              // a shape on which Python raises (§4.1 step 4)
}

// StateStore reads users/{uid} (field byok) through docstore; one document read.
type StateStore interface{ BYOKState(ctx context.Context, uid string) (State, error) }

type BYOK struct{ /* store, cache, pepper, clock, metrics */ }
func NewBYOK(store StateStore, pepper string, c clock.Clock, reg prometheus.Registerer) (*BYOK, error)
func (b *BYOK) Name() string // "byok"
func (b *BYOK) For(method, pattern string, p apix.Policy) (apix.Admit, error)
// Invalidate drops uid from this process's cache. gp-27 R10/R11 call it after their write.
func (b *BYOK) Invalidate(uid string)

// Fences is the whole wiring: Closed(ReadMode(env)) first, then the BYOK fence.
func Fences(env func(string) (string, bool), docs *docstore.Store, c clock.Clock, reg prometheus.Registerer) []apix.Fence
```

`apix` changes are the captain's ([`requests/fence-port.md`](requests/fence-port.md)): `Fence{Name; For}`, `Admit func(ctx,
Principal, Input) (Principal, *Error)`, `ErrRefuseRoute`, `Principal.Keys []string`, `Policy.BYOK BYOKMode`, and
`Config.Fences []Fence`. The shell refuses with 500 `unknown` when an `Admit` changes anything but `Keys`.

**Captain wiring, one line**, in `newServer` before `apix.New` (`cmd/apid/main.go:172`; `builder.go` builds no server):

```go
cfg.shell.Fences = authfences.Fences(b.Env, b.Docs, b.Clock, b.Metrics)
```

### 4.3 Reads, cache, budget

| Situation | Firestore reads | Redis ops |
| --- | --- | --- |
| G1/G2, any request | 0 | 0 |
| G3, no non-empty `X-BYOK-*` header (mobile, web, non-BYOK desktop) | **0** | 0 |
| G3, header, cache hit | 0 | 0 |
| G3, header, cache miss | 1 (`users/{uid}`) | 0 |

- Process cache: TTL 30 s and 1024 entries, the same as Python (`byok.py:72-74`). It stores `State`, never the decision: activity
  is evaluated against `now` on every request, as Python does with cached state. Errors are not cached. Misses are singleflighted per uid.
- Bound: reads/day ≤ instances × distinct uids sending BYOK headers × 2880. Each read is counted in `apid_byok_state_reads_total{result=hit|miss|error|malformed}`.
- Go does not read Python's Redis `subscription_cache` (`database/users.py:387-397`, `fsr_read_cache.py:271-336`). Reading Firestore
  is fresher. Go's staleness is ≤ 30 s. Python's is ≤ 30 s in process plus ≤ 60 s in Redis (`fsr_read_cache.py:174`), and the Redis part is
  lever-gated (`firestore_read_levers.py:132-143`).
- Each read is bounded by `min(request deadline, 2 s)`. A timeout counts as `error`.

## 5. `gp-27` unblock

| `gp-27` slice | Needs from this lane | Contract |
| --- | --- | --- |
| Slice 2: R7 `/v1/users/me/usage-quota` | `BYOKValidate` (default) | `call.Principal().Keys` contains `anthropic` → `Free (BYOK)` quota. Python reads `request_has_byok_provider`, which requires *validated* keys (`subscription.py:209-211`), and `Keys` holds only validated providers. |
| Slice 2: R8/R9 `/v1/users/budget-choice` | `BYOKRecovery` (path in `byok.py:112-120`) | `Keys` contains `deepgram` → allowance `byok`. A mismatch never refuses and yields `Keys=nil`. |
| Slice 3: R10/R11 `/v1/users/me/byok-active` | `BYOKRecovery`; `Invalidate`; pepper parity; writer fence | The write runs inside `redisx.Writing(ctx,"subscription_cache",uid,fn)` (`entitlements/requests/fsr-writer-fence.md`; Python `fsr_read_cache.py:339-382`, `database/users.py:442-460`), then calls `BYOK.Invalidate(uid)` whether or not the write succeeded. Go peppers with the **same** `BYOK_FINGERPRINT_PEPPER` ref as Python ([`requests/byok-pepper-parity.md`](requests/byok-pepper-parity.md)). |

Cross-instance staleness after an enrolment (≤ 30 s) equals Python's. `gp-27` R12 stays on Python.

## 6. Declared departures

| # | Case | Python | Go | Why accepted |
| --- | --- | --- | --- | --- |
| D1 | Deleting account and BYOK mismatch | the middleware answers first: BYOK 403 | deletion-gate 403 | The captain fixed fences after the gate. The deletion response is the more correct one. Both are 403. |
| D2 | BYOK mismatch on a route whose accepted class is not Firebase (`AuthNone`, optional audience, service, key classes) while the caller also sends a Firebase bearer | the middleware answers 403 | served | These routes act for no tenant and read no BYOK key in Go. The difference is on the wire only. |
| D3 | Several enrolled providers fail | the detail names the first in Firestore map iteration order | names the first in ascending order | The detail names a different provider and the status is the same. The harness records Python's order (case b12). If it is stable and differs, Go adopts it. |
| D4 | A `uid-nb` route outside the recovery list (e.g. `routers/storefront.py:129`) | validated only by the middleware | `BYOKValidate` | Go is stricter (fails closed). Revisit if parity shows a client path that depends on it. |
| D5 | G3 refused | registration writes already ran (`endpoints.py:374-397`) | nothing written | A refused request has no side effects in Go. |
| D6 | G1/G2 on | Python fences per request and exempts control paths | tenant-principal routes are not mounted | Fails closed. Python serves them. |

## 7. Crash, staleness, fail-closed and race matrix

| Event | Python | Go | Safe because |
| --- | --- | --- | --- |
| G1 env flips on in Python first | fenced | old `apid` serves unfenced | flip order + preflight (§3); until both hold, no Go tenant route takes traffic |
| `apid` revision starts with G1/G2 on | — | tenant routes refused, service routes mount, readiness unaffected | gauge > 0 is the signal |
| Ambiguous G1 value (`enabled`) | off | refused | fail closed |
| G2 `""`/`OFF`/bogus | 503 on every user request | refused | equivalent outcome |
| BYOK state read error or timeout | middleware clears keys and continues (`byok.py:216-223`) | admit, `Keys=nil`, not cached | no BYOK entitlement without validated keys (§5), so a failure never grants anything |
| Malformed `byok` | same as the read-error row | admit, `Keys=nil`, cached 30 s, `result=malformed` | same |
| Enrolment rotated on Python | other instances stale ≤ 90 s | Go stale ≤ 30 s: an old-key request is still admitted, a new-key request is refused until expiry | recovery paths never refuse, so the user can re-post |
| Heartbeat crosses 7 d while cached | evaluated per call | evaluated per request | the cache stores state, not the decision |
| 50 concurrent misses for one uid | up to 50 reads | 1 read (singleflight) | — |
| Cache full | TTLCache eviction | LRU eviction, counted | the read bound in §4.3 holds |
| Marker lands after the gate, before the handler | handler fence | `docstore.Fenced` refuses (`gp-28` G2.1) | the BYOK fence does not touch tenant data |
| Go R10 write while Python cached `byok` in Redis | — | writer fence forces a fall-through | `fsr-writer-fence` |
| Go R10 END script fails after BEGIN | writer set retained, so reads fall through until the generation TTL | same | Python semantics |
| Pepper differs between Go and Python | — | a fingerprint written by one runtime fails the other's check: lockout | pepper preflight (§5) |
| An `Admit` changes the Tenant | — | 500 `unknown` | shell invariant |

## 8. Verification plan (before Slice 1 code is approved, then before ramp)

Pure rule (`byokrules`, table test): b1 no header → 0 store calls; b2 empty header = absent; b3 missing document; b4 `active:false`; b5
truthiness of `1`, `"x"`, `[]`, `{}`, null; b6 `last_seen_at` missing, a string, in the future, exactly 7 d, 7 d + 1 s; b7 match on the plain form,
extra header dropped; b8 match on the peppered form, the plain form while a pepper is set, and the identity form while it is unset; b9 missing; b10 mismatch;
b11 enrolled provider `mistral` (unknown name) → missing; b12 two failures → order (D3); b13 `fingerprints` a list, `fp` a
number, `fp` non-ASCII → malformed; b14 recovery: mismatch → admit nil, match → keys; b15 enrolled map empty → admit nil.

Emulator and fault injection (Firestore emulator, fake clock, `apitest`): e1 two requests within 30 s → 1 read, at 30 s + 1 ms → 2;
e2 50 concurrent misses → 1 read; e3 emulator stopped or 2 s stall → admit nil, `result=error`, and the next request reads again;
e4 `Invalidate` → next request reads; e5 D1 order (deleting account and mismatch → gate 403); e6 a BYOK refusal leaves the Redis
limiter counter unchanged; e7 a fence that rewrites the Tenant → 500 `unknown`; e8 an `AuthDevAPIKey` route with BYOK headers → 0 reads.

Startup (`cmd/apid`): s1 `ACCOUNT_CUTOVER_ENFORCEMENT` ∈ {`1`,`true`,` ON `,`yes`,`enabled`} → one route of **each** of the seven
tenant-principal classes refused, and `AuthNone`/`AuthInternalOIDC`/`AuthAdminKey` routes mounted (`gp-28` case 19); s2 unset, `off`, `0`,
`false`, `no` → everything mounts; s3 `DIRECTORY_ROUTING_MODE` ∈ {`new_owners`,`""`,`OFF`,`x`} → refused, and unset or `off` → mounts;
s4 `-print-env` lists both keys and `BYOK_FINGERPRINT_PEPPER` under `apid`; s5 `BYOKRecovery` on a non-recovery path, or a
recovery path without it → `Mount` error; s6 drift test: the Go recovery list equals `byok.py:112-120`, pinned in the parity corpus.

Parity (`parityd` against Python, same emulator): cases b7–b15 over bearer requests on one mounted `AuthFirebaseUser` route
(`edge` `GET /v1/flags`) and on `gp-27` R8 for recovery. Status and body must be equal, except D1–D3 rows, which are asserted as declared. Cross-runtime:
p1 a Python R10 enrolment is visible to Go within 30 s; p2 a fingerprint peppered by Go verifies in Python and the reverse, with the same pepper;
p3 with different peppers the lockout reproduces, which shows the preflight carries the load.

Ramp READBACK: `apid_byok_state_reads_total` against the §4.3 bound, and the `omi_api_requests_total{reason=~"byok_.*"}` share
equal to Python's 403 BYOK share on the same routes.

## Requests

| File | To | Blocks |
| --- | --- | --- |
| [`requests/fence-port.md`](requests/fence-port.md) | `gp-00-captain` | Slice 1 (the `apix` port, `Principal.Keys`, `Policy.BYOK`, one wiring line) |
| [`requests/startup-fence-evidence.md`](requests/startup-fence-evidence.md) | `gp-00-captain`, coordinating thread | every tenant-principal route (G2 evidence on remaining services, flip order, preflight, README state) |
| [`requests/byok-pepper-parity.md`](requests/byok-pepper-parity.md) | `gp-00-captain`, `gp-27-entitlements` | `gp-27` Slice 3 |
