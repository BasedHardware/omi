# Request: `MCP Key First Used` from Go

To: `gp-14-telemetry` and `gp-00-captain`. This is the same shared product-event port as action-items' [product-telemetry](../../action-items/requests/product-telemetry.md). From: `gp-35-mcp`. Status: open.

Python emits `MCP Key First Used` after the first authentication of a key whose `last_used_at` is null. It dedupes with `SET NX mcp:key:first_use:{key_id} EX 604800` (`backend/database/mcp_api_key.py:461-463`, `backend/database/redis_db.py:825-836`, `backend/utils/mcp_key_telemetry.py:56-70`).

Until Go can claim and emit that event, the `mcpkeys` touch writes nothing for a never-used key (DESIGN D2). A key used only on Go routes would then keep a null `last_used_at`, which the app shows as never used. Slice 1 does not ramp past a shadow or canary cohort until this port exists.
