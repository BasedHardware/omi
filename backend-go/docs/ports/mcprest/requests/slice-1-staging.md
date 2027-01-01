# MCP REST staging after #28170

`mcprest.Unit` constructs two unmounted GET routes. Both declare `EffectMutation` because fresh-key admission may update `last_used_at`. Keep them off read-only mounts.

- Use `mcpkeys.TenantReads` for goals, list and sync and `mcpkeys.FencedGrants` for memory grants. Each operation uses `ReadTenant`. The list scans the bounded legacy prefix when short. Sync reads the 501st row in the same snapshot and resumes at the last returned stored row.
- `mcpkeys.New` provides authentication and `KeyUse.Touch`. A dedicated key authority implementing `GlobalKeys` is still required. Never expose `mcp_api_keys` through generic global reads. Only tests use the allowlisted announcements collection. Missing authority returns 503 on authoritative lookup.
- Before cutover, bind the principal and key reference to the same request and enforce the deletion gate, fences, scope, limiter and touch in order. The staging wrapper checks scopes and spends the custom limiter slot. See [scope step](apix-scope-step.md).
- Resolve [fences](fence-gates.md), [first-use reporting](key-first-use-event.md), [manifest](route-policy-manifest.md) and [registration](apid-registration.md) before serving traffic. The original integration requests describe separate work.
