# Request: update contracts §2 to §5 to match the compiled `apix`

To: `gp-00-captain`. From: `gp-01-apix`. The contracts say that where the compiler or the Python behaviour disagrees with their text, the text is fixed. These are the differences between `contracts.md` (2026-12-10) and `internal/platform/apix` as it compiles. Each line is what the code has.

## Signatures

1. **`New` takes the deletion gate.** `New(cfg Config, auth Authenticators, gate Gate, limits Limiter, reg *prometheus.Registry, c clock.Clock, log *slog.Logger) (*Server, error)`. The contracts' signature has no way to supply the gate, and the gate is an adapter (`internal/adapters/apigate`), so it cannot be built inside `apix`.
2. **`Policy.Deletion DeletionGate`** is a new required field: `GateEnforced`, `GateOpen`, `GateNone`. It is how a unit declares the routes Python's gate lets through (`routers/account_deletion.py:52-90`).
3. **`RateLimit` has five fields**, not two: `Name`, `Subject`, `Max int`, `Window time.Duration`, `Outage RateOutage`. The limit is stated on the route (no shared table for twenty lanes to edit), and `Outage` carries the manifest's `fail_open` / `fail_closed`. A route with no limit uses the value `apix.NoRateLimit()`, which is explicit, not the zero value.
4. **`Principal.RateKey string`** is new: the limiter subject an API-key authenticator computes (`endpoints.py:800,819`), used when `RateLimit.Subject` is `SubjectAPIKey` or `SubjectAppKey`.
5. **`AuthAdminKeyUID`** is a tenth `AuthClass`. The contracts put the `<ADMIN_KEY><uid>` form "behind `AuthAdminKey`", but the two differ in what they prove: the header form is a service principal with no tenant, the prefix form is a user principal. One class for both would let a user route see an empty tenant. The manifest also names them apart (`admin_key`, `admin_key_uid_prefix`). A request authenticated this way is counted with reason `admin_impersonation` when it succeeds.
6. **`Route.Verify func(in Input, now time.Time) (Principal, *Error)`** is new, and required exactly when `Policy.Auth` contains `AuthSignedToken`. `Authenticators` is one authenticator per class for the whole server; a signed link is verified by the unit's own pure rule, so it has to travel with the route.
7. **`StreamWriter`** is `interface { Write(p []byte) (int, error); Flush() error }`. `Output.Stream` keeps the signature of the first stubs, `func(ctx context.Context, w StreamWriter) error` (three merged units use it). **`Output.StreamWithCall func(ctx context.Context, call Call, w StreamWriter) error`** is new, for a stream that leaves the process: the stream runs after the handler has returned, when the handler's own `Call` has ended and may not be captured, so the shell hands it a `Call` of its own, valid until the stream ends or `Config.StreamMax` passes.
8. **`Call` is minted for tests by `apix.CallForTest(tb testing.TB, spec apix.TestCall)`**, which `apitest.CallForTest` wraps. `Call` has an unexported method, so another package cannot implement it. Archcheck should treat `apix.CallForTest` like `queue.GuardedForTest`.
9. **`MaxBodyBytes` has a "no body" value**, `apix.BodyNone` (-1), for routes that take none. Zero still does not mount.
10. **`Server.AddReadiness(name string, probe func(context.Context) error) error`** registers what `/readyz` asks; **`Server.Handler()`** and **`Server.OpsHandler()`** expose the two muxes (API; health, readiness, metrics) so the kit binary and tests can serve them without a listener. `Serve` listens on `Config.Addr` and `Config.OpsAddr`.

17. **`Mount` returns `*MountError{Unit, Problems}`**: every problem of the unit at once, not the first.
18. **`Server.Addrs() (api, ops net.Addr)`** reports the two listeners once `Serve` is listening, so a test or a binary can bind port 0.
19. **`Unit.Series() int`** is the series arithmetic `Mount` charges against `Config.MaxSeries`; `apitest.CheckSeries` uses it.
20. **`apitest` has more than the six names in the contracts**: `Mount(unit, deps) (*Kit, error)`, `Open(tb, unit, deps) *Kit`, `Kit{Server, Registry}` with `Handler()`, `Logs()` and `LeakedUID()`, `Deps{Gate, Limiter, Auth, AdminKey, Clock, Log, Timeouts, MaxSeries}`, the stand-ins `OpenGate{}` and `Unlimited{}`, `Bearer(uid)`, and `CheckDepartures(tb, Departures{Design, Corpus, Tests})`, which also accepts a Go test named in the departure's row as its assertion. `Handler(unit, deps)` requires `deps.Gate` and `deps.Limiter`: there is no default that silently opens the gate.
21. **`AuthClass` is a string type** with the values the first stubs had. Two of its constants are initialised from untyped constants (`developerKeyClass`, `signedLinkClass`) only because gosec G101 reads a string literal assigned to a name containing `APIKey` or `Token` as a credential.

## Closed sets

11. **`Surface`, `DataDomain` and `TimeoutClass` mirror the Python enums** in `backend/scripts/route_policy_inventory.py:88-128` one for one (minus `unknown` and `websocket`), not the shorter list in contracts §3, because `apitest.CheckPolicies` compares them with the manifest.

## Behaviour

12. **Undecodable JSON is 422, not 400.** FastAPI 0.121 answers `422` with type `json_invalid` and `loc ["body", <offset>]`; reason `bad_json`. `apix.BadJSON(offset)` builds it.
13. **`Mount` cannot refuse "an undeclared reason" a handler will emit later.** What it refuses is a malformed declaration: no reasons, a duplicate, a name the shell reserves, a name that is not a metric-safe token. A reason emitted at run time that the unit did not declare is served with its status and counted as `unknown`.
14. **Order.** The contracts list "deadline" after "rate limit". The deadline is armed before authentication, so it bounds authentication, the gate and the limiter too, as Python's `TimeoutMiddleware` does (`main.py:201`). The clock-skew refusal is checked at the same point, before authentication, as in Python. Route and method matching and CORS come before the body is read.
15. **The unknown-error 500 body is JSON** as the contracts say; Python sends the same words as `text/plain`. Listed as departure A6 in the DESIGN note so the harness expects it.
22. **New shell reasons**: `shutdown` (the grace ended while the request ran: `503`, `Retry-After: 1`), `client_closed` (recorded as 499, nothing written), `cors_refused`, `clock_skew`, `admin_impersonation` (a successful request through the `<ADMIN_KEY><uid>` form), `auth_unavailable` (an authenticator could not decide: `503`).
23. **A fourth shell metric**, `omi_api_limiter_fallback_total{unit,outcome}` with outcome `outage_allowed` or `shadow_refusal`: the two ways a limited route serves a request the limiter did not clear. Contracts §2 name three metrics; without this one a fail-open path would be silent.
24. **`Allow` on a 405 lists every method the path accepts** (departure A8), and **the `json_invalid` 422 has no `ctx`** (departure A9).
16. **`pattern/manifest mismatch` is not a `Mount` refusal.** `Mount` has no manifest at run time (the binary does not ship `backend/`). The comparison is `apitest.CheckPolicies`, in tests.
