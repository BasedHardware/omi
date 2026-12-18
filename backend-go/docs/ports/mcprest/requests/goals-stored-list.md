# Request: the stored goal list

To: `gp-25-goals`. From: `gp-35-mcp`. Status: open (rev 2).

`GET /v1/mcp/goals` returns `get_all_goals(uid, include_inactive)` as stored (`backend/database/goals.py:439-464`). That is every field of each document, overlaid by `normalize_goal_storage` (`:344-379`), newest `created_at` first, with dateless docs last. A row that fails normalization is skipped (`:389-406`).

`goalstore.list` projects a field allowlist through `goalWire` (`internal/adapters/goalstore/read.go:41-88`), which is the `/v1/goals/all` shape. Please add:

```go
func (s *Store) StoredList(ctx context.Context, call apix.Call, includeInactive bool) ([]map[string]any, error)
```

It should run inside one `ReadTenant`, read with no field mask, and reuse `normalized`. It must match `get_all_goals` exactly (rev 2):

- **Skip on any normalization error.** Skip a row whenever `normalize_goal_storage` would raise `AttributeError`, `TypeError` or `ValueError` (`goals.py:399-405`). That includes metric parsing (`_metric_from_storage`, `:352`), not only a non-list `success_criteria`. A store read error still fails the call.
- **Second `is_active` filter.** When `includeInactive` is false, drop rows whose *normalized* `is_active` is false (`goals.py:461-462`), after normalization and even though the query already filtered `is_active == true`.
- **Stable newest-first sort.** Sort on the coerced `created_at`, with missing values as `datetime.min` (`goals.py:258-259`). Use `sort.SliceStable` with a strict "later than" comparator, which reproduces Python's stable `sort(reverse=True)` (`:463`): ties keep stream order. Never sort ascending and then reverse.

The binary adapts it to `mcprest.Goals`. The data domain stays `action_items` until a goals domain exists (goals [integration request](../../goals/requests/integration.md)).
