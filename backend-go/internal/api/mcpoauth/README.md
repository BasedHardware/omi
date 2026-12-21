# MCP and OAuth HTTP boundary

`apid` registers `MetadataUnit` and `HostedReads`. The latter serves GET, HEAD
and stateless DELETE on `/v1/mcp` and `/v1/mcp/sse`, plus the API-key-only
`GET /v1/mcp/chat/wait`. Its two POST handlers support JSON-RPC and SSE for
`get_conversations`, `get_conversation_by_id`, `get_memories` and `search_memories`.
Only these four tools are advertised. The full `Unit` stays unmounted. The URL map
keeps POST, the trailing-slash alias, interactive OAuth, issuance and writes on Python. See [the design](../../../docs/ports/mcpoauth/DESIGN.md)
for the route inventory, required verifier contracts and storage bindings.

| Rule | Tests |
|---|---|
| JSON-RPC, SSE, scope and grant checks, cursor binding and owner projections | `cmd/apid.TestMCPRPC*` |
| Hosted admission, voice stream lease, post-wake scope, deletion and revocation | `cmd/apid.TestMCPHostedHTTP`, `cmd/apid.TestMCPAuthBudget` |
| Explicit effects and mountable paths | `TestRoutes`, `TestDiscovery`, `TestTransport` |
| Owner isolation, redaction and scope checks | `TestKeys`, `TestProductRoutes` |
| Provider state expires and has one winner | `TestStateRace`, `TestIntegration` |
| CSRF, PKCE, token rotation and revocation | `TestApp`, `TestToken` |
| Tools, instructions and scopes are generated from Python; read-only scopes reach every read tool; lifecycle keys are declared in every output schema | `TestRegistry`, `TestOutputSchemaGuidance`, `TestLifecycle`, `rules.TestScopeTable`, `backend/tests/unit/test_mcp_go_registry_gen.py` |

`registry_gen.json` and `rules/scopes_gen.go` are generated from
`backend/utils/mcp_server/registry.py`, `backend/utils/mcp_context.py` and
`backend/config/mcp_scopes.py`. Never edit them; change the Python source and run
`backend/.venv/bin/python backend-go/scripts/gen_mcp_registry.py`.
