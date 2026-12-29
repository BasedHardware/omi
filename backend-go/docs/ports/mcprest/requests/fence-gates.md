# Request: G1, G2 and L1 before Slice 1 takes traffic

To: `gp-28-account-lifecycle` and `gp-33` (G1, G2), `gp-27-entitlements` (L1), `gp-00-captain` (README gate table). From: `gp-35-mcp`. Status: open (rev 2).

Python runs these on every MCP-key request, after the deletion gate and before the scope check (`backend/dependencies.py:165-171`). The order inside `apix` is the same: gate, then fences, then scope, then limiter. The shell's `Fence` slot must run for `AuthMCPKey` principals ([apix-scope-step](apix-scope-step.md) item 3).

| Gate | Python | Needed before Slice 1 serves |
| --- | --- | --- |
| G1 account cutover | `backend/dependencies.py:48-61`, `backend/utils/other/endpoints.py:246-261` | A `Fence` adapter that admits `AuthMCPKey` tenants, or the production values file showing cutover enforcement off |
| G2 directory plane | `backend/dependencies.py:167-170`, `endpoints.py:57-68`, `backend/config/directory_routing.py:16-22` | A `Fence` adapter that admits `AuthMCPKey` tenants, or `DIRECTORY_ROUTING_MODE=off` in the production values |
| L1 MCP daily cap | `backend/dependencies.py:733-745`, `backend/utils/ladder_v1.py:119-154`, `backend/config/ladder_v1.py:30-33` | `LADDER_V1_MCP_DAILY_CAPS_ENABLED` off in the production values, or a port that also sets `X-Omi-Usage-State`, `X-Omi-Usage-Reset-At` and `X-Omi-Storefront-Trigger` on success. `Fence` cannot set success headers today. |

Ask the captain to update `docs/ports/README.md` "Before any user route serves":

- **Widen G1 and G2.** Today they gate only routes that accept `AuthFirebaseUser`. They should also gate routes that accept `AuthMCPKey`, so a fence adapter written for Firebase users alone does not clear Slice 1.
- **Add L1**, scoped to `AuthMCPKey` and `AuthDevAPIKey` routes.
