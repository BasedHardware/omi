# MCP and OAuth HTTP boundary

This package is unmounted. See [the design](../../../docs/ports/mcpoauth/DESIGN.md)
for the route inventory, required verifier contracts and storage bindings.

| Rule | Tests |
|---|---|
| Explicit effects and mountable paths | `TestRoutes`, `TestDiscovery`, `TestTransport` |
| Owner isolation, redaction and scope checks | `TestKeys`, `TestProductRoutes` |
| Provider state expires and has one winner | `TestStateRace`, `TestIntegration` |
| CSRF, PKCE, token rotation and revocation | `TestApp`, `TestToken` |
| Tools, instructions and scopes are generated from Python; read-only scopes reach every read tool; lifecycle keys are declared in every output schema | `TestRegistry`, `TestOutputSchemaGuidance`, `TestLifecycle`, `rules.TestScopeTable`, `backend/tests/unit/test_mcp_go_registry_gen.py` |

`registry_gen.json` and `rules/scopes_gen.go` are generated from
`backend/utils/mcp_server/registry.py`, `backend/utils/mcp_context.py` and
`backend/config/mcp_scopes.py`. Never edit them; change the Python source and run
`backend/.venv/bin/python backend-go/scripts/gen_mcp_registry.py`.
