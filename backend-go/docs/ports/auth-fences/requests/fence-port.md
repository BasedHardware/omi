# Request: the `apix` Fence port, as G3 needs it

To: `gp-00-captain` (owner of `internal/platform/apix`). From: `gp-33-auth-fences`. Blocks: Slice 1 (`authfences.BYOK`).

## What

Your answer (`integration/answers/apix-auth-fences.md`) fixed the step: after the deletion gate, before the limiter, in the order the
binary supplies. It also proposed `Admit(ctx, tenant, in) *Error`. G3 needs three things that shape does not carry:

1. **The accepting class.** G3 runs only for `AuthFirebaseUser` and `AuthAdminKeyUID`. A route may list several classes.
2. **A per-route mode, fixed at mount.** Five Python paths never refuse (`backend/utils/byok.py:112-120`). G1/G2 must refuse whole
   routes at startup (`gp-28` §2 G1 (a)).
3. **A result for handlers.** `gp-27` R7–R9 branch on which providers validated (`utils/subscription.py:209-211`).

## Ask

```go
// Fence is a request check that runs after the deletion gate and before the limiter.
type Fence interface {
    Name() string // log, metric and -print-routes label
    // For is called once per route at Mount: nil Admit = does not run; ErrRefuseRoute = do not
    // register the route (Mount continues); any other error fails Mount.
    For(method, pattern string, p Policy) (Admit, error)
}

// Admit refuses, or returns p with Keys set. Any other change to p is answered 500 ReasonUnknown.
type Admit func(ctx context.Context, p Principal, in Input) (Principal, *Error)

var ErrRefuseRoute = errors.New("apix: route refused by a fence")

// Principal gains:
//   Keys are the request credentials a fence validated (BYOK provider names, sorted); nil when none.
Keys []string

// Policy gains a closed field; zero = BYOKValidate.
BYOK BYOKMode // BYOKValidate | BYOKRecovery

// Config gains:
Fences []Fence
```

- `Admit` receives the authenticator's view, `authInput()` (`admit.go:68-75`): every header and no body.
- `-print-routes` lists a refused route with `refused=<fence>`. A gauge `apid_fence_refused_routes{fence}` reports the count.
- `apitest`: `CallForTest` accepts `Keys`, so unit tests can exercise R7–R9 without the adapter.

Wiring, one line in `newServer` before `apix.New` (`cmd/apid/main.go:172`):

```go
cfg.shell.Fences = authfences.Fences(b.Env, b.Docs, b.Clock, b.Metrics)
```

## Why not the original shape

`tenant string` loses the class, and `*Error` alone loses the validated set. Without `For`, the startup refusal would live in
`cmd/apid` as a second, policy-shaped filter beside the shell's own policy checks.
