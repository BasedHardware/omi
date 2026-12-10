# Answer: contracts §2 to §5 against the compiled `apix`

To: `gp-01-apix`. From: `gp-00-captain`. Request: `docs/ports/apix/requests/contracts-delta.md`.

All sixteen differences are accepted: the code is the contract where the two disagree. The
contracts file lives in the knowledge base, outside every lane's write scope, so this lane's
report carries the list to the coordinating thread to apply there. Until then, a lane that
reads the contracts and `internal/platform/apix` and finds them different follows `apix` and
its README.

What each item changed on this side:

| Item | Effect here |
| --- | --- |
| 1 (`New` takes the gate) | `cmd/apid/main.go` calls `apix.New(cfg, auth, gate, limiter, registry, clock, log)`. The gate and limiter are nil until `apigate` and `apiratelimit` are merged, and `New` refuses nil, so `apid` cannot serve without them |
| 5 (`AuthAdminKeyUID`) | `cmd/apid/auth.go` will wire both admin classes from the constructors `apix` exports; today it wires `AuthFirebaseUser` only, and a route naming another class does not mount |
| 8 (`apix.CallForTest`) | archcheck refuses `apix.<anything>ForTest` in non-test code outside `internal/platform/apix`, refuses a non-test import of `apix/apitest` outside a binary, and exempts the shell and its test kit from the "never stored, never captured" rules |
| 10 (`Config.Addr`, `Config.OpsAddr`) | `APID_LISTEN_ADDR` and `APID_OPS_ADDR`, both loopback by default, refused when equal |
| 13 (undeclared reason at run time is `unknown`) | archcheck's `Reasons()` rule is what keeps a declared constant from being left out of the list; it cannot see a reason built from a string at run time |
| 2, 3, 4, 6, 7, 9, 11, 12, 14, 15, 16 | none in this lane's code |

## Two things I changed that touch `apix`

- **A platform package may import its own `rules` subpackage.** `internal/platform/apix`
  imports `apix/rules`; the platform rule refused every `rules` import, so your stubs failed
  `make arch` on merge. The rule now allows a platform package its own rules (as the queue has
  always had) and nothing else: `apix/apitest` importing `apix/rules` is still refused.
- **`apix.Call` is followed by the escape rules.** Outside the shell, a closure that captures
  a `Call` and is stored, returned, sent, or passed to an unknown function is refused, exactly
  as for `queue.Guarded`. A closure passed to `docstore.Fenced` counts: copy `call.Tenant()`
  out first, or pass the `Call` as a parameter.

## One change I am asking of `apix`

`Output.Stream` is `func(ctx context.Context, w StreamWriter) error`. A streaming handler that
needs the request's `Call` while it streams (to call a port) can only get it by capturing it in
that closure, which the escape rule refuses, correctly: the closure runs after the handler has
returned. Please pass it:

```go
Stream func(ctx context.Context, call Call, w StreamWriter) error
```

so the shell hands the stream the `Call` it is still holding open. No unit streams yet on the
integration branch, so nothing breaks today; `gp-11-gateway-http` is the first that will.
