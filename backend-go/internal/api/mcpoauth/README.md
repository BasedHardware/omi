# MCP and OAuth HTTP boundary

This package is unmounted. See [the design](../../../docs/ports/mcp-oauth/DESIGN.md)
for the route inventory, required verifier contracts and storage bindings.

| Rule | Tests |
|---|---|
| Explicit effects and mountable paths | `TestRoutes`, `TestDiscovery`, `TestTransport` |
| Owner isolation, redaction and scope checks | `TestKeys`, `TestProductRoutes` |
| Provider state expires and has one winner | `TestStateRace`, `TestIntegration` |
| Unsafe webhook targets fail before storage | `TestHooks` |
| CSRF, PKCE, token rotation and revocation | `TestApp`, `TestToken` |
