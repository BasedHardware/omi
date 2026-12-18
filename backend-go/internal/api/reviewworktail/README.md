# Review and workflow HTTP tail

| Rule | Test |
| --- | --- |
| Reject invalid bodies before invoking a port | `TestInvalidRequests` |
| Validate generation, idempotency and card path inputs | `TestHeadersAndPaths` |
| Require authenticated ownership on the shell | `TestTenantFences` |

See [design and route inventory](../../../docs/ports/reviewworktail/DESIGN.md).
