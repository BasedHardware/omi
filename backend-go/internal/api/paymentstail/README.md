# paymentstail

Unmounted D5 billing HTTP routes. See [design](../../../docs/ports/paymentstail/DESIGN.md).

* TestRoutePolicies compares reviewed route policies and rate limits.
* TestValidation checks request rejection before any provider effect.
* TestInventory and TestRoutes in paymentstailstore cover method ownership and the full shell.
