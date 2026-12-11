# Request: a vector-search adapter for `GET /v1/action-items/search`

To: the owner of the vector index port. From: `gp-16-actionitems`.

The unit declares `actionitems.Search.Search(ctx, call, query, limit) ([]string, error)`: embed
the query, ask the index (namespace `ACTION_ITEMS_NAMESPACE`) for the caller's nearest item ids
(`backend/database/vector_db.py`, `search_action_items_by_vector`). Python returns no ids when
the index is not configured or fails.

No adapter exists. `cmd/apid/mount_actionitems.go` fills the port with a stand-in that returns
no ids, so search answers `{"action_items": []}`. The paid call must be keyed by
`call.Operation("search")`. The rest of the route (batch read, dropping locked items) is tested
with a stand-in index: `TestSearchAndIDsReadThroughTheStore`.
