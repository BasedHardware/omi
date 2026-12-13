# integrationstail

Dark HTTP unit for calendar mutations, Google reads, imports, messaging and X. See [design](../../../docs/ports/integrationstail/DESIGN.md) for the route audit and port contracts.

`TestRouteDifference` mounts the exact audited route set. The store package runs HTTP tests through the same shell, including `TestValidation` and `TestBoundaries` for rejected input.
