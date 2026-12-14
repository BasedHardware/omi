# devtail

Dark developer HTTP unit. Supply a Store to Unit. There is no binary registration.

- `TestRouteInventory` pins the 19 method and path pairs and their gate.
- `TestScopeDefaults` distinguishes legacy nil scopes from explicit empty scopes.
- `TestInvalidBodies` and `TestSearchValidation` cover validation before mutation.

See [the audit](../../../docs/ports/devtail/DESIGN.md) for ownership and remaining integration work.
