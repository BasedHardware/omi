# adminopstail

The unit has no production mount. See [DESIGN](../../../docs/ports/adminopstail/DESIGN.md).

| Rule | Test |
| --- | --- |
| Inventory and exclusions | `TestInventory` |
| Distinct scheduler and ledger scopes | `TestScope` |
| Closed requests, approvals, consent and time bounds | `TestValidation` |
| Content-free technical reports | `TestTechnicalReport` |
| Prompt audiences and order | `TestRollout` |
| Half-hour gate and absent receipt secret | `TestHalfHour` |
| HTTP status, access, response projections and writes | `TestHTTPRoutes` |
