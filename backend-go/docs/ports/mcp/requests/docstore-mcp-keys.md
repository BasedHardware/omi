# Request: `mcp_api_keys` in docstore

To: `gp-00-captain` (owner of `internal/platform/docstore/global_read.go` and `global_tx.go`). From: `gp-35-mcp`. Status: open.

1. **Global equality query, `limit 1`.** The query is `mcp_api_keys where hashed_key == <sha256 hex>` with a per-call deadline (Python: 5 s, `backend/database/mcp_auth_read.py:20,61-63`). It returns the doc id, the fields and absence, and keeps an RPC failure distinct from "no document". `ReadGlobal` addresses only one ref.
2. **Add `mcp_api_keys` to `globalTransactional`.** The touch reads `mcp_api_keys/{key_id}` and updates `{id, last_used_at, app_id, scopes, explicit_scopes}`. Python writer: `backend/database/mcp_api_key.py:465-484`.

The tenant grant read in the touch (`users/{uid}/memory_control/app_key_memory_grants`) uses the existing `FencedRead`. Go writes no tenant document.
