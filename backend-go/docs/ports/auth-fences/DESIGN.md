DESIGN: G1 (account cutover) and G2 (directory plane) close by an `apid` startup refusal, because each is a pure environment switch that is off in production. G3 (BYOK enrolment) is per-user Firestore state keyed by request headers with no switch, so it ships as a live `Fence` adapter. That adapter is Slice 1 of this lane and the prerequisite `gp-27` Slices 2–3 consume.

> **Rev 2 (2026-12-11), answering the review of `80347f4bf7c7` (REVISE BEFORE CODE).** B1: G1 and G2 now use one startup
> mechanism, Round 10's `refuseUnfencedCutover` (`cmd/apid/builder.go:142-156`), extended to `DIRECTORY_ROUTING_MODE`. With either
> switch on, `apid` does not start. `authfences.Closed`, `ErrRefuseRoute` and `apid_fence_refused_routes` are gone, and the G1 parse is
> fail-closed. B2: G3 reads `users/{uid}` through a new single-read `docstore` method with a field mask
> ([request](requests/docstore-user-root-read.md)). N1: the pure rule lives in `internal/adapters/authfences/rules`. N2: an empty pepper
> counts as unset. N3: header bytes are transcoded latin-1 to UTF-8 before hashing. N4: `Fences` returns an error, and print mode
> never builds it. N5: the preflight also covers GKE Python workloads. Base `go-port/integration` `86d97bfbbd99`.

# auth-fences: the three fences inside Python's user-auth dependency

Unit `auth-fences`. Lane `gp-33-auth-fences`. Adapter `internal/adapters/authfences`. Base `go-port/integration`
`86d97bfbbd99` (rev 1: `08132ca50cdc`). Python is cited at `main` `a09850cd62d`. Inputs: the captain's answers
(`integration/answers/apix-auth-fences.md`, `integration/answers/account-lifecycle-cutover-fence-evidence.md`), the `apix` request (`apix/requests/auth-fences.md`), `gp-28` G1
(`lane/gp-28-account-lifecycle` `ee250520f934`, `account-lifecycle/DESIGN.md` §2 G1, which passed review as DESIGN OK), and `gp-27`
(`lane/gp-27-entitlements` `bbbec199fe31`, `entitlements/DESIGN.md`).

SECURITY-FINDING: count=4 (redacted — see private tracker SCA-8351)

## 1. Verdict

| Fence | Python switch | Dynamic per-user or per-request state that can turn it on | Production evidence (`ro-prod`, read 2026-12-11T06:21Z, no user data) | Go answer |
| --- | --- | --- | --- | --- |
| G1 cutover | env `ACCOUNT_CUTOVER_ENFORCEMENT`, on iff value ∈ {1,true,on,yes} after strip+lower (`config/account_cutover.py:16-17`). | None. When the switch is off, `evaluate_account_cutover_access` returns before any Redis or Firestore read (`access.py:108-109`). Every auth lane checks the same function first (`endpoints.py:254`, `dependencies.py:51`, `mcp_server/auth.py:62`, WS `endpoints.py:567,601,673`). | `off` on all five Cloud Run backend services (`backend-p118351b-61730`, `backend-sync-p280743c-mux1`, `backend-integration-4d43231-48518859940-1`, `backend-projection-pump-69ba4fa-45432239458-1`, `backend-sync-backfill-p280743c-mux1`). Unset (meaning `off`) on `desktop-backend-118351bb3795-48663902266-1`. | **Startup refusal**: `refuseUnfencedCutover` (`cmd/apid/builder.go:142-156`), as the captain chose (option (a)). |
| G2 directory plane | env `DIRECTORY_ROUTING_MODE`. Off iff unset or exactly `off` (`config/directory_routing.py:9-22`). Any other value, including `""` and `OFF`, raises inside the `try` and becomes 503 on every user request (`endpoints.py:60-68`). | None. `routing_active()` is env-only (`database/directory/router.py:35,125-127`). The Postgres directory, Redis epoch and `runtime_percent` are read only after it returns true (`router.py:129-170`). | `DIRECTORY_ROUTING_MODE` **unset** (meaning `off`) on the serving revisions of all six Cloud Run services: `backend`, `backend-sync`, `backend-integration`, `desktop-backend`, `backend-projection-pump`, `backend-sync-backfill` (`ro-prod`, read 2026-12-11T07:10Z). GKE Python workloads are not yet read ([request](requests/startup-fence-evidence.md), ask 1). | **Startup refusal**: the same function, extended to this key (§3). |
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
| 3 | G1 cutover (`:362`) | not reached: with the switch on, `apid` does not start (§3) |
| 4 | G2 plane (`:363`) | not reached: with the switch on, `apid` does not start (§3) |
| 5 | registration writes (`:374-397`) | not a fence: `pilot` unit (`docs/ports/pilot/DESIGN.md:21`) |
| 6 | G3 in the dependency (`:401`) | **`authfences.BYOK` Admit** (new step: fences, in `Config.Fences` order) |
| 7 | locked-content recovery, cohorts (`:404-407`) | not a fence |
| 8 | rate limit (`with_rate_limit` wraps the uid dependency, `:838-847`) | `limit` (`admit.go:97-126`) |

A fence refusal spends no limiter slot, as in Python.

### 2.2 Auth-class matrix

Tenant-principal classes are those whose `Kind()` is not `KindService`, as `refuseUnfencedCutover` tests them: every class except
`AuthNone`, `AuthInternalOIDC` and `AuthAdminKey`. A route with `Policy.OptionalFirebaseAudience` also blocks startup, whatever its classes.

| `apix` class (`policy.go:47-70`) | Kind (`policy.go:85-97`) | Deletion gate | G1/G2 on: `apid` refuses to start if a mounted route lists it | G3 BYOK Admit | Python lane |
| --- | --- | --- | --- | --- | --- |
| `AuthFirebaseUser` | tenant | per `Policy.Deletion` | yes | **runs** | `endpoints.py:312-409`, `:412-465` |
| `AuthAdminKeyUID` | tenant | per policy | yes | **runs** (the middleware's `verify_token` accepts the admin form, `endpoints.py:181-189`) | same dependency |
| `AuthDevAPIKey` | tenant | per policy | yes | skip (no Firebase token; the middleware's verify fails, so keys are cleared, `byok.py:216-223`) | `dependencies.py:275-307` |
| `AuthMCPKey` | tenant | per policy | yes | skip | `dependencies.py:94-178`, `mcp_server/auth.py:168-186` |
| `AuthMCPOAuth` | tenant | per policy | yes | skip | `mcp_server/auth.py:188-200` |
| `AuthSupportCaller` | either | per policy | yes (can carry a tenant) | skip | — |
| `AuthSignedToken` | either | per policy | yes (can carry a tenant) | skip | — |
| `AuthNone` | service | n/a | no (yes with `OptionalFirebaseAudience`) | skip (D2) | — |
| `AuthInternalOIDC` | service | n/a | no | skip | — |
| `AuthAdminKey` | service | n/a | no | skip | — |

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

There is one mechanism for both fences: Round 10's `refuseUnfencedCutover(units)` (`cmd/apid/builder.go:142-156`, called at
`cmd/apid/main.go:152-156` after `mountAll` and before `newServer`). When a switch is on and any mounted route lists a class whose
`Kind()` is not `KindService`, or sets `Policy.OptionalFirebaseAudience`, `serve` returns an error and the process exits before it
listens. No route mounts, so service routes do not serve either. This is the captain's option (a)
(`integration/answers/account-lifecycle-cutover-fence-evidence.md`). `authfences` has no G1/G2 code, no `Fence`, no route
refusal and no metric. The changes to `cmd/apid` are the captain's, as code
([`requests/startup-fence-evidence.md`](requests/startup-fence-evidence.md) ask 0):

| Key | Read | Go treats as off | Anything else |
| --- | --- | --- | --- |
| `ACCOUNT_CUTOVER_ENFORCEMENT` | already through `builder.Env` (`readRaw`, `config.go:76`; `printOnly` calls `readRaw(b.Env)`, `main.go:78`) | unset, or trimmed and lowercased ∈ {`""`, `off`, `0`, `false`, `no`} | on. **Change:** today `config.go:76` tests Python's on-set {`1`,`true`,`on`,`yes`}, so an ambiguous value such as `enabled` reads as off in Go. The off-set inverts that, so the parse fails closed. It is a strict superset of Python's on-set. |
| `DIRECTORY_ROUTING_MODE` | **new**, in `readRaw` through the same `env`, untrimmed | unset, or exactly `off` | on. Includes set-but-empty `""`, `OFF` and ` off`. Python raises for every value outside {`off`,`new_owners`} and answers 503 (`config/directory_routing.py:9-22`, `endpoints.py:60-68`), so refusing is the equivalent outcome. |

Because both keys are read in `readRaw` under unit `apid`, `apid -print-env` lists them, and `-print-env`/`-print-routes` never
evaluate them. `main.go:152` becomes `if cfg.cutoverEnforced || cfg.directoryRouting`. The error names the key that is on, so the
function takes the key name for its message. Nothing else about it changes: the class test, the optional-audience test and the call site stay.

Zero reads ever. Python's exemptions (the always-reachable prefixes `access.py:29-37`, also skipped by G2 at `endpoints.py:58`, and the
deletion-status dependency `endpoints.py:216-243`) are not served by Go either. That fails closed.

The refusal protects only a process whose own environment carries the switch. A revision that cannot start never becomes Ready, and Cloud
Run keeps traffic on the last Ready revision, which has the switch off and serves unfenced. Two rules close that gap:

1. **Flip order.** To enable: ramp every Go tenant-principal route to 0. Deploy `apid` with the switch on: **the `apid` revision with the
   flag on never becomes Ready; confirm this, with Go tenant routes already ramped to 0.** Only then deploy Python with the switch on. To
   disable: deploy Python with it off, then `apid` with it off, and confirm that revision is Ready before any Go route ramps up again.
2. **Release preflight.** A Go tenant-principal route takes traffic only while the serving revisions of `apid` and of every Python workload
   that serves tenant requests (Cloud Run, and GKE if any, see N5 below) render both keys off.

N5: whether any GKE Python workload serves tenant HTTP or WebSocket through `get_current_user_uid` (candidates by chart name:
`backend-listen`, `pusher`) is not yet established. The preflight must enumerate them before it can claim "every Python workload".

Both rules are in [`requests/startup-fence-evidence.md`](requests/startup-fence-evidence.md).

## 4. G3: the live adapter

### 4.1 Rule (pure, `internal/adapters/authfences/rules`)

The package is named `rules` so `tools/archcheck/roles.go:58` classifies it as `roleRules` and enforces purity (imports limited to
`pureStdlib`, `roles.go:109-112`). That list has no `crypto/*`, so hashing and constant-time comparison live in the adapter and reach the
rule as one function value (`Verify` below). The rule decides. The adapter gathers the facts.

Inputs: the providers whose header is present and non-empty among `x-byok-{openai,anthropic,gemini,openrouter,deepgram}`
(`byok.py:99-105`, first value only, empty treated as absent, `:193-196`); the route's `BYOKMode`; the decoded `State`; `now`; and
`Verify(provider, storedFP string) bool`, built by the adapter over the raw header values and the pepper.

1. No non-empty header: admit with `Keys=nil`, and do not read state (`byok.py:252-256`).
2. `Active` = Python truthiness of `byok.active` (bool true, non-zero number, non-empty string/array/map, any timestamp). A
   missing document or field counts as inactive. `last_seen_at` must be a timestamp with `now − last_seen_at ≤ 604800 s`. The bound is
   inclusive, and a future timestamp counts as active (`byok.py:264-269`, `database/users.py:377`). Inactive: admit with `Keys=nil`
   (`byok.py:271-274`).
3. Active: for each stored `(provider, fp)` in ascending provider order (D3), the header must be present (else **missing**), and
   `Verify(provider, fp)` must hold (else **mismatch**). Success: `Keys` = the stored providers that validated. Extra headers are dropped.
   An empty stored map admits with `Keys=nil`.
4. Python raises (and the middleware clears the keys and continues, `byok.py:216-223`) when the state is not a map, `fingerprints`
   is not a map, or a stored `fp` is not an ASCII string. In each case Go admits with `Keys=nil` and counts `result=malformed`.
5. Refusal by mode. `BYOKValidate` (default, Python `get_current_user_uid*`) refuses with missing or mismatch. `BYOKRecovery` (exactly
   the five paths of `byok.py:112-120`) never refuses. On mismatch it admits with `Keys=nil`, and on match with the validated set
   (`byok.py:211-215`).

`Verify` (adapter, `authfences/digest.go`) reproduces `byok.py:285-292`:

- **Header bytes (N3).** Starlette decodes header bytes as latin-1, and `raw_key.encode()` (`byok.py:285`) re-encodes that string as
  UTF-8. Go's `net/http` keeps the raw bytes, so the adapter maps every byte `b` to `rune(b)` and encodes it as UTF-8 before hashing. ASCII
  keys are unchanged. A byte ≥ 0x80 becomes two bytes, as in Python. `request_fp = hex(SHA-256(transcoded))`.
- **Pepper (N2).** Python reads `os.getenv('BYOK_FINGERPRINT_PEPPER', '')` and tests `if not _BYOK_PEPPER` (`byok.py:34,55`), so set
  but empty is the same as unset. Go reads the key untrimmed (a space is a pepper in Python) and treats `""` as unset. Set:
  `peppered = hex(HMAC-SHA256(pepper, request_fp))`. Unset: `peppered = request_fp` (identity).
- Match iff `subtle.ConstantTimeCompare(peppered, stored)` or `subtle.ConstantTimeCompare(request_fp, stored)`, as Python accepts both forms.

`Keys` holds provider names only. **Go never carries or exposes a raw BYOK key**: no Go route calls a provider with a user key.

### 4.2 Types

```go
package rules

type Mode uint8 // Validate | Recovery, from apix.Policy.BYOK
type State struct {
    Active       bool              // Python truthiness
    LastSeen     time.Time
    HasLastSeen  bool              // false unless a Firestore timestamp
    Fingerprints map[string]string
    Malformed    bool              // a shape on which Python raises (§4.1 step 4)
}
type Input struct {
    Present []string // providers with a non-empty header
    Mode    Mode
    State   State
    Now     time.Time
    Verify  func(provider, storedFP string) bool
}
type Result struct {
    Keys   []string // sorted; nil when none
    Refuse Refusal  // None | Missing | Mismatch, with the provider for the detail
}
func Decide(in Input) Result
```

```go
package authfences

// StateStore reads users/{uid} with a field mask on byok: one document read
// (docstore request, requests/docstore-user-root-read.md).
type StateStore interface {
    BYOKState(ctx context.Context, live docstore.Live) (rules.State, error)
}

type BYOK struct{ /* store, cache, pepper, clock, metrics */ }
// NewBYOK errors on a nil store or clock, a pepper that is not valid UTF-8, or a metric
// that cannot be registered.
func NewBYOK(store StateStore, pepper string, c clock.Clock, reg prometheus.Registerer) (*BYOK, error)
func (b *BYOK) Name() string // "byok"
// For returns (Admit, nil) for a route a tenant can reach with a Firebase class, (nil, nil)
// for a route it does not run on, and an error (Mount fails) for a BYOKRecovery mode on a
// path outside the recovery list or a recovery path without it.
func (b *BYOK) For(method, pattern string, p apix.Policy) (apix.Admit, error)
// Invalidate drops uid from this process's cache. gp-27 R10/R11 call it after their write.
func (b *BYOK) Invalidate(uid string)

// Fences is the whole wiring: today, the BYOK fence alone.
func Fences(pepper string, docs *docstore.Store, c clock.Clock, reg prometheus.Registerer) ([]apix.Fence, error)
```

The `Admit` builds the `docstore.Live` from its own arguments: `Err()` is `ctx.Err()`, and `Tenant()` is `Principal.Tenant`. The store
reads `users/{live.Tenant()}`, so a fence can read only the tenant the shell authenticated.

`apix` changes are the captain's ([`requests/fence-port.md`](requests/fence-port.md)): `Fence{Name; For}` with `For` returning
`(Admit, error)` or `(nil, nil)`, `Admit func(ctx, Principal, Input) (Principal, *Error)`, `Principal.Keys []string`, `Policy.BYOK
BYOKMode`, and `Config.Fences []Fence`. The shell refuses with 500 `unknown` when an `Admit` changes anything but `Keys`.

**Captain wiring**, in `newServer` before `apix.New` (`cmd/apid/main.go:182`; `builder.go` builds no server):

```go
fences, err := authfences.Fences(cfg.byokPepper, b.Docs, b.Clock, b.Metrics)
if err != nil {
    return nil, fmt.Errorf("auth fences: %w", err)
}
cfg.shell.Fences = fences
```

**Errors and print mode (N4).** A `NewBYOK` error comes back from `Fences`, then from `newServer`, then from `serve`, so `apid` exits
before it listens, like an `authenticators` error (`main.go:170`). `-print-env` and `-print-routes` never reach `newServer`
(`printOnly`, `main.go:77-96`), so they never call `Fences` and cannot fail on a nil `Docs`, `Metrics` or `Clock`. `BYOK_FINGERPRINT_PEPPER`
is read in `readRaw` (untrimmed, through `builder.Env`, like `ADMIN_KEY`) into `cfg.byokPepper`, so `-print-env` lists it under `apid`
even though print mode never builds the fence. A `For` error fails `server.Mount` in `serve` only.

### 4.3 Reads, cache, budget

| Situation | Firestore reads | Redis ops |
| --- | --- | --- |
| G1/G2, any request | 0 | 0 |
| G3, no non-empty `X-BYOK-*` header (mobile, web, non-BYOK desktop) | **0** | 0 |
| G3, header, cache hit | 0 | 0 |
| G3, header, cache miss | 1 (`users/{uid}`, field mask `byok`) | 0 |

- Process cache: TTL 30 s and 1024 entries, the same as Python (`byok.py:72-74`). It stores `State`, never the decision: activity
  is evaluated against `now` on every request, as Python does with cached state. Errors are not cached. Misses are singleflighted per uid.
- Bound: reads/day ≤ instances × distinct uids sending BYOK headers × 2880. Each read is counted in `apid_byok_state_reads_total{result=hit|miss|error|malformed}`.
- Go does not read Python's Redis `subscription_cache` (`database/users.py:387-397`, `fsr_read_cache.py:271-336`). Reading Firestore
  is fresher. Go's staleness is ≤ 30 s. Python's is ≤ 30 s in process plus ≤ 60 s in Redis (`fsr_read_cache.py:174`), and the Redis part is
  lever-gated (`firestore_read_levers.py:132-143`).
- Each read is bounded by `min(request deadline, 2 s)`. A timeout counts as `error`.
- The read is the new `docstore` single-document root read ([request](requests/docstore-user-root-read.md)). Today no `docstore`
  method can do it in one read under `archcheck`: `ReadGuarded` addresses only `users/{uid}/<collection>/<id>`
  (`docstore.go:195-224`), `ReadGlobal` refuses `users/` (`global_read.go:16-19,144-147`), and `Reader` is reserved for two adapters
  (`tools/archcheck/roles.go:163-192`). **Fallback only**, if the request is declined: `FencedRead` with one `Tx.Get` of the root,
  which reads the deletion marker first. That is 2 reads per miss, the whole document without a mask, and the bound above doubles.

## 5. `gp-27` unblock

| `gp-27` slice | Needs from this lane | Contract |
| --- | --- | --- |
| Slice 2: R7 `/v1/users/me/usage-quota` | `BYOKValidate` (default) | `call.Principal().Keys` contains `anthropic` → `Free (BYOK)` quota. Python reads `request_has_byok_provider`, which requires *validated* keys (`subscription.py:209-211`), and `Keys` holds only validated providers. |
| Slice 2: R8/R9 `/v1/users/budget-choice` | `BYOKRecovery` (path in `byok.py:112-120`) | `Keys` contains `deepgram` → allowance `byok`. A mismatch never refuses and yields `Keys=nil`. |
| Slice 3: R10/R11 `/v1/users/me/byok-active` | `BYOKRecovery`; `Invalidate`; pepper parity; writer fence | The write runs inside `redisx.Writing(ctx,"subscription_cache",uid,fn)` (`entitlements/requests/fsr-writer-fence.md`; Python `fsr_read_cache.py:339-382`, `database/users.py:442-460`), then calls `BYOK.Invalidate(uid)` whether or not the write succeeded. Go peppers with the **same** `BYOK_FINGERPRINT_PEPPER` ref as Python ([`requests/byok-pepper-parity.md`](requests/byok-pepper-parity.md)). The pepper-parity preflight's output, including whether a secret ref is present, stays on the private tracker (SCA-8351) and in operator logs, never in public docs. |

Cross-instance staleness after an enrolment (≤ 30 s) equals Python's. `gp-27` R12 stays on Python.

## 6. Declared departures

| # | Case | Python | Go | Why accepted |
| --- | --- | --- | --- | --- |
| D1 | Deleting account and BYOK mismatch | the middleware answers first: BYOK 403 | deletion-gate 403 | The captain fixed fences after the gate. The deletion response is the more correct one. Both are 403. |
| D2 | BYOK mismatch on a route whose accepted class is not Firebase (`AuthNone`, optional audience, service, key classes) while the caller also sends a Firebase bearer | the middleware answers 403 | served | These routes act for no tenant and read no BYOK key in Go. The difference is on the wire only. |
| D3 | Several enrolled providers fail | the detail names the first in Firestore map iteration order | names the first in ascending order | The detail names a different provider and the status is the same. The harness records Python's order (case b12). If it is stable and differs, Go adopts it. |
| D4 | A `uid-nb` route outside the recovery list (e.g. `routers/storefront.py:129`) | validated only by the middleware | `BYOKValidate` | Go is stricter (fails closed). Revisit if parity shows a client path that depends on it. |
| D5 | G3 refused | registration writes already ran (`endpoints.py:374-397`) | nothing written | A refused request has no side effects in Go. |
| D6 | G1/G2 on | Python fences per request and exempts control paths | `apid` does not start, so no Go route serves, service routes included | Fails closed. Python serves everything while the switch is on. |

## 7. Crash, staleness, fail-closed and race matrix

| Event | Python | Go | Safe because |
| --- | --- | --- | --- |
| G1 env flips on in Python first | fenced | old `apid` serves unfenced | flip order + preflight (§3); until both hold, no Go tenant route takes traffic |
| `apid` revision starts with G1/G2 on | — | `serve` returns an error before listening; the revision never becomes Ready; Cloud Run keeps the previous Ready revision | flip order step 1 ramps Go tenant routes to 0 first and confirms the revision is not Ready (§3) |
| Ambiguous G1 value (`enabled`) | off | `apid` does not start | fail closed (needs the off-set parse, §3) |
| G2 `""`/`OFF`/bogus | 503 on every user request | `apid` does not start | equivalent outcome |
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
| Pepper set to `""` | treated as unset (`byok.py:55`) | treated as unset | parity (N2) |
| `NewBYOK` fails (nil store, bad pepper, duplicate metric) | — | `Fences` → `newServer` → `serve` error; `apid` exits before listening | never serves without the fence |
| An `Admit` changes the Tenant | — | 500 `unknown` | shell invariant |

## 8. Verification plan (before Slice 1 code is approved, then before ramp)

Pure rule (`authfences/rules`, table test; `Verify` is a stub): b1 no header → 0 store calls; b2 empty header = absent; b3 missing document; b4 `active:false`; b5
truthiness of `1`, `"x"`, `[]`, `{}`, null; b6 `last_seen_at` missing, a string, in the future, exactly 7 d, 7 d + 1 s; b9 missing; b10 mismatch;
b11 enrolled provider `mistral` (unknown name) → missing; b12 two failures → order (D3); b13 `fingerprints` a list, `fp` a
number, `fp` non-ASCII → malformed; b14 recovery: mismatch → admit nil, match → keys; b15 enrolled map empty → admit nil.

Digest (`authfences`, table test against vectors computed by Python's own `byok.py` functions): b7 match on the plain form, extra header
dropped; b8 match on the peppered form, the plain form while a pepper is set, the identity form while it is unset, and the identity form
while `BYOK_FINGERPRINT_PEPPER=""` (set but empty = unset, N2), plus a pepper of one space, which is a pepper; b16 a header value with bytes
≥ 0x80 hashes as Python's latin-1 decode then UTF-8 `.encode()` (N3), and an ASCII key is unchanged.

Emulator and fault injection (Firestore emulator, fake clock, `apitest`): e1 two requests within 30 s → 1 read, at 30 s + 1 ms → 2;
e2 50 concurrent misses → 1 read; e3 emulator stopped or 2 s stall → admit nil, `result=error`, and the next request reads again;
e4 `Invalidate` → next request reads; e5 D1 order (deleting account and mismatch → gate 403); e6 a BYOK refusal leaves the Redis
limiter counter unchanged; e7 a fence that rewrites the Tenant → 500 `unknown`; e8 an `AuthDevAPIKey` route with BYOK headers → 0 reads.

Startup (`cmd/apid`): s1 `readConfig` with `ACCOUNT_CUTOVER_ENFORCEMENT` ∈ {`1`,`true`,` ON `,`yes`,`enabled`,`2`} → enforced; with unset,
`""`, `off`, ` OFF `, `0`, `false`, `no` → not enforced; s2 `DIRECTORY_ROUTING_MODE` ∈ {`new_owners`,`""`,`OFF`,` off`,`x`} → on, unset or
`off` → off; s3 with either on, `run` returns an error naming that key and never listens when one route of **each** of the seven
tenant-principal classes, or one `AuthNone` route with `OptionalFirebaseAudience`, is mounted, while a set of only `AuthNone`/
`AuthInternalOIDC`/`AuthAdminKey` routes is accepted (the existing `TestCutoverEnforcementRefusesEachTenantCapableAuthClass`,
extended to G2 and the audience flag); s4 `-print-env` with nil `Docs` exits 0 and lists `ACCOUNT_CUTOVER_ENFORCEMENT`,
`DIRECTORY_ROUTING_MODE` and `BYOK_FINGERPRINT_PEPPER` under `apid`, and `-print-routes` with nil `Docs` exits 0 (N4); s5 `BYOKRecovery` on
a non-recovery path, or a recovery path without it → `Mount` error; s6 drift test: the Go recovery list equals `byok.py:112-120`, pinned
in the parity corpus; s7 `NewBYOK` with a nil store or a non-UTF-8 pepper → `newServer` returns the error and `serve` never listens (N4).

Parity (`parityd` against Python, same emulator): cases b7–b15 over bearer requests on one mounted `AuthFirebaseUser` route
(`edge` `GET /v1/flags`) and on `gp-27` R8 for recovery. Status and body must be equal, except D1–D3 rows, which are asserted as declared. Cross-runtime:
p1 a Python R10 enrolment is visible to Go within 30 s; p2 a fingerprint peppered by Go verifies in Python and the reverse, with the same pepper;
p3 with different peppers the lockout reproduces, which shows the preflight carries the load.

Ramp READBACK: `apid_byok_state_reads_total` against the §4.3 bound, and the `omi_api_requests_total{reason=~"byok_.*"}` share
equal to Python's 403 BYOK share on the same routes.

## Requests

| File | To | Blocks |
| --- | --- | --- |
| [`requests/fence-port.md`](requests/fence-port.md) | `gp-00-captain` | Slice 1 (the `apix` port, `Principal.Keys`, `Policy.BYOK`, the wiring) |
| [`requests/docstore-user-root-read.md`](requests/docstore-user-root-read.md) | `gp-00-captain` (`docstore` owner) | Slice 1 (the 1-read G3 budget) |
| [`requests/startup-fence-evidence.md`](requests/startup-fence-evidence.md) | `gp-00-captain`, coordinating thread | every tenant-principal route (`refuseUnfencedCutover` extension and G1 parse, GKE evidence, flip order, preflight, README state) |
| [`requests/byok-pepper-parity.md`](requests/byok-pepper-parity.md) | `gp-00-captain`, `gp-27-entitlements` | `gp-27` Slice 3 |
