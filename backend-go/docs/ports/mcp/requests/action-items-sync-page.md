# Request: the action-item sync page, and List as the MCP list uses it

To: `gp-16-actionitems`. From: `gp-35-mcp`. Status: open.

1. **`SyncPage`**, ported from `backend/database/action_item_sync.py:28-78`:
   - `updated_at >= since`, ordered `updated_at ASC, __name__ ASC`, `start_after(after)`, `select(ACTION_ITEMS_LIST_SELECT_FIELDS)` (`backend/database/action_items.py:379-406`), `limit+1`.
   - Rows are prepared like `prepare_action_item_for_read`.
   - `resume` is the raw stored `updated_at` (nanoseconds kept) and doc id of the last emitted row, present only when the lookahead row exists.
   - A missing index returns a sentinel the binary maps to `mcprest.ErrIndexBuilding`.
   - It must run inside one `FencedRead`.
2. **`List` without a budget.** The MCP list passes no `ListReadBudget` (`backend/utils/mcp_server/handlers/action_items.py:53-60`). Confirm that the zero `Budget` reproduces `database/action_items.py:658-793` with only the 2,000 hard cap, and that rows keep `is_locked`, `source`, `conversation_id` and `deleted`.
