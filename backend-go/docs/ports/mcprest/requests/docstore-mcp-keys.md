# Request: `mcp_api_keys` in docstore

To: `gp-00-captain` (owner of `internal/platform/docstore/global_read.go` and `global_tx.go`). From: `gp-35-mcp`. Status: open (rev 2).

1. **Dedicated authority query, `limit 1`.** The query is `mcp_api_keys where hashed_key == <sha256 hex>` with a per-call deadline (Python: 5 s, `backend/database/mcp_auth_read.py:20,61-63`). It returns the doc id, the fields, or absence. An RPC failure must stay distinct from "no document". `ReadGlobal` addresses only one ref.
2. **Provide a dedicated key transaction without opening generic global access.** On every `Fresh` path, the touch reads `mcp_api_keys/{key_id}` inside a transaction. That includes keys that need a repair or have never been used, where nothing is written. The read is the existence check, and a missing document refuses the request.
   - When the touch does write, it updates **only** `{last_used_at}`. It never writes `id`, `app_id`, `scopes`, `explicit_scopes` or any value carried on the principal.
   - A transaction that writes nothing must still be allowed to commit or roll back cleanly, at a cost of 1 read.
   - Python's writer, for reference: `backend/database/mcp_api_key.py:476-491`.

The tenant grant read in the touch (`users/{uid}/memory_control/app_key_memory_grants`) uses the existing `ReadTenant`. Go writes no tenant document.
