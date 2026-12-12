> The platform interface landed in #28170. Production wiring remains deferred.

# Request: the `apix` Fence port, as G3 needs it

To: `gp-00-captain` (owner of `internal/platform/apix`). From: `gp-33-auth-fences`. Blocks: Slice 1 (`authfences.BYOK`).

Rev 2: G1 and G2 no longer use this port. They stop the process at startup through `refuseUnfencedCutover`
(`cmd/apid/builder.go:142-156`; [`startup-fence-evidence.md`](startup-fence-evidence.md) ask 0). So the port has no route-refusal
path: `ErrRefuseRoute`, `refused=<fence>` in `-print-routes`, and the `apid_fence_refused_routes` gauge are withdrawn.

## What

Your answer (`integration/answers/apix-auth-fences.md`) fixed the step: after the deletion gate, before the limiter, in the order the
binary supplies. It also proposed `Admit(ctx, tenant, in) *Error`. G3 needs three things that shape does not carry:

1. **The accepting class.** G3 runs only for `AuthFirebaseUser` and `AuthAdminKeyUID`. A route may list several classes.
2. **A per-route mode, fixed at mount.** Five Python paths never refuse (`backend/utils/byok.py:112-120`), and a wrong mode must fail
   `Mount`.
3. **A result for handlers.** `gp-27` R7–R9 branch on which providers validated (`utils/subscription.py:209-211`).

## Ask

```go
// Fence is a request check that runs after the deletion gate and before the limiter.
type Fence interface {
    Name() string // log and metric label
    // For is called once per route at Mount. It returns (Admit, nil) when the fence runs on
    // the route, (nil, nil) when it does not, and an error to fail Mount.
    For(method, pattern string, p Policy) (Admit, error)
}

// Admit refuses, or returns p with Keys set. Any other change to p is answered 500 ReasonUnknown.
type Admit func(ctx context.Context, p Principal, in Input) (Principal, *Error)

// Principal gains:
//   Keys are the request credentials a fence validated (BYOK provider names, sorted); nil when none.
Keys []string

// Policy gains a closed field; zero = BYOKValidate.
BYOK BYOKMode // BYOKValidate | BYOKRecovery

// Config gains:
Fences []Fence
```

- `Admit` receives the authenticator's view, `authInput()` (`admit.go:68-75`): every header and no body. Header values are the raw
  bytes `net/http` read. The adapter transcodes them to match Starlette (`auth-fences/DESIGN.md` §4.1, N3); the shell does not.
- `apitest`: `CallForTest` accepts `Keys`, so unit tests can exercise R7–R9 without the adapter.

Wiring in `newServer` before `apix.New` (`cmd/apid/main.go:182`). A `Fences` error fails startup like an `authenticators` error
(`main.go:170`). Print mode never calls `newServer`, so it never builds the fences:

```go
fences, err := authfences.Fences(cfg.byokPepper, b.Docs, b.Clock, b.Metrics)
if err != nil {
    return nil, fmt.Errorf("auth fences: %w", err)
}
cfg.shell.Fences = fences
```

`cfg.byokPepper` is `BYOK_FINGERPRINT_PEPPER`, read untrimmed in `readRaw` through `builder.Env` so `-print-env` lists it under `apid`.

## Why not the original shape

`tenant string` loses the class, and `*Error` alone loses the validated set. Without `For`, the recovery-mode check would live in
`cmd/apid` as a second, policy-shaped filter beside the shell's own policy checks.
