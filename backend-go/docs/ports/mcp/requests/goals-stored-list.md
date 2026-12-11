# Request: the stored goal list

To: `gp-25-goals`. From: `gp-35-mcp`. Status: open.

`GET /v1/mcp/goals` returns `get_all_goals(uid, include_inactive)` as stored (`backend/database/goals.py:439-464`). That is every field of each document, overlaid by `normalize_goal_storage` (`:344-379`), newest `created_at` first, with dateless docs last. A row that fails normalization is skipped (`:389-406`).

`goalstore.list` projects a field allowlist through `goalWire` (`internal/adapters/goalstore/read.go:41-88`), which is the `/v1/goals/all` shape. Please add:

```go
func (s *Store) StoredList(ctx context.Context, call apix.Call, includeInactive bool) ([]map[string]any, error)
```

It should run inside one `FencedRead`, read with no field mask, and reuse `normalized`. The binary adapts it to `mcprest.Goals`. The data domain stays `action_items` until a goals domain exists (goals [integration request](../../goals/requests/integration.md)).
