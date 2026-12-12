# Support admin

Slice 1 inspection behavior and route declarations. See [DESIGN](../../../docs/ports/support-admin/DESIGN.md) and the [staging handoff](../../../docs/ports/support-admin/WIRING.md).

| Rule | Test |
| --- | --- |
| Existing restrictions stay in force through the deadline. Expired stages follow the configured decay path and legacy warnings get a bounded window. | `TestReadTimeFairUseDecay` |
| Operator admission, audit ordering, target refusal, response projections, limit and Slice 1 route inventory | HTTP tests in [supportadminstore](../../adapters/supportadminstore/route_test.go) |
