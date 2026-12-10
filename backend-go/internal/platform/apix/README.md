# apix: the one HTTP shell

Every ported API unit mounts on this package. A unit builds an `apix.Unit` (routes, each with
a full `Policy`, and its reasons); `Server.Mount` validates it and serves each route through
one fixed pipeline. A unit never imports `net/http`.

Design, Python citations, crash and race table: [`docs/ports/apix/DESIGN.md`](../../../docs/ports/apix/DESIGN.md).
Differences from the swarm contracts: [`docs/ports/apix/requests/contracts-delta.md`](../../../docs/ports/apix/requests/contracts-delta.md).

**Status: type stubs.** The exported names and signatures are final for wave 0. `Server.Mount`,
`Serve`, `AddReadiness` and the `apitest` checks return "not built yet" until the shell lands
on this branch.

## What a unit writes

```go
func Unit(p Ports) apix.Unit {
    return apix.Unit{
        Name:    "action-items",
        Reasons: Reasons(),
        Routes: []apix.Route{{
            Method: "GET", Pattern: "/v1/action-items/{action_item_id}",
            Policy: apix.Policy{
                Auth:         []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
                Deletion:     apix.GateEnforced,
                RateLimit:    apix.NoRateLimit(),
                Timeout:      apix.TimeoutDefault,
                MaxBodyBytes: apix.BodyNone,
                Surface:      apix.SurfaceFirstPartyApp,
                DataDomain:   apix.DomainActionItems,
            },
            Handle: apix.Typed(decodeGet, p.get, encodeItem),
        }},
    }
}
```

- `decode func(apix.Input) (Req, *apix.Error)` is the only place the request is validated.
  Return `apix.Invalid(apix.Issue{...})` for FastAPI's 422 list, `apix.BadJSON(offset)` for a
  body that is not JSON.
- The handler returns `*apix.Error{Status, Reason, Detail}` for every case it knows. Any other
  error is a 500 with reason `unknown`.
- A port that leaves the process takes the `apix.Call`. It is a `docstore.Live`: pass it to
  `Store.Fenced` and `Store.FencedRead`. Use `call.Operation(step)` as the identity of a paid
  or external call.
- In tests, `apitest.CallForTest(t, "uid-test-1")` gives a port a live call, and
  `apitest.Handler(unit, deps)` serves the unit on the real shell. Authenticate a test request
  with `Authorization: Bearer <apitest.TestAdminKey><uid>`.

## Rules and the tests that hold them

| Rule | Test |
| --- | --- |
| `Typed` runs decode, then the handler, then encode; a refused decode never reaches the handler | `TestTypedRunsDecodeThenHandlerThenEncode` |
| `Call.Operation` is the same for one idempotency key, tenant, route and step, and differs when any of them differs; with no key it is per request | `TestCallOperationIsStableForAnIdempotencyKeyAndUniqueWithout`, `TestOperationMaterial`, `TestOperationMaterialWithoutAKeyIsPerRequest`, `TestOperationMaterialFieldsCannotBleedIntoEachOther` |
| Every closed set lists each value once, every auth class has a principal kind, every timeout class a default | `TestClosedSetsListEveryValueOnce` |
