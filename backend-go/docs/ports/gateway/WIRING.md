# Wiring `cmd/gatewayd`

State on 2026-12-10: the binary builds and constructs the unit; it does not serve, because
`apix.Server.Mount` and `Serve` are stubs on `go-port/integration`. Nothing deploys it.

| Piece | Where | State |
| --- | --- | --- |
| Configuration | `cmd/gatewayd/config.go`; `gatewayd -print-env` lists every key | reads Python's variable names with Python's precedence and defaults |
| Unit | `mountGateway` in `cmd/gatewayd/main.go` → `gateway.New` | built |
| Store | `gatewaystore.New` over `docstore.Open` (project `LLM_GATEWAY_IDEMPOTENCY_CUSTOMER_PROJECT`) | built, emulator-tested |
| Providers | `gatewayproviders.New` with a public-dial HTTP client; `openai` only | built, loopback-tested |
| Policy plane | `gatewaypolicybridge.Unavailable` | stub: every chat and embeddings request is refused until gp-10 merges |
| Shell | `apix.New(...).Mount(unit)` | returns "not built yet" |
| Deletion gate, rate limiter | `unused{}`: no route declares either | refuses if ever asked |
| Metrics | `gatewayd_requests_total{route,reason}`, `gatewayd_ledger_attempts_total{delivery}` on the binary's registry | registered; served by the shell's ops listener when it exists |

Before this can take traffic: the shell (requests/apix-gateway-shell.md), the policy plane
(requests/policy-plane-bridge.md), unowned ledger writes (requests/docstore-create-unowned.md),
the usage-units annotation (requests/usage-units-shadow.md), streaming and the other
surfaces listed as not done in DESIGN.md, and a recorded corpus (ORACLE.md).

No Dockerfile, chart or workflow exists for it, by the lane's rules.
