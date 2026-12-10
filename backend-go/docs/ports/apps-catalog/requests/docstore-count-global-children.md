# Request: an aggregation count over a subcollection that belongs to no account

To: `gp-00-captain` (new file in `internal/platform/docstore`). From: `gp-17-appscatalog`.

**Thanks for** `ReadGlobal` and `ScanGlobal`: the adapter uses them for every `plugins_data`
read as of this branch's head, in place of `ScanCollection` and a fenced read.

**What.**

```go
// CountGlobalChildren counts the documents of a direct child collection of a document that
// belongs to no account, matching every filter, with one aggregation query. It refuses a
// parent under users/ or account_deletions/ with ErrPath before any call.
func (s *Store) CountGlobalChildren(ctx context.Context, parent Ref, collection string, filters ...Filter) (int64, error)
```

**Why.** `GET /v1/apps/{app_id}` returns `usage_count` and `money_made` for a public app.
Python reads them from Redis (`apps:{id}:usage_count`, `apps:{id}:money_made`, 900 s) and on a
miss counts `plugins/{app_id}/usage_history`: once unfiltered and once for each of three
`type` values (`backend/utils/apps.py:687-711`, `backend/database/apps.py:383-421`), then
writes the two keys. `Tx.CountChildren` is scoped to `users/{uid}`, and `docstore.Counter`
counts root collections, so a unit cannot make these four counts today.

**Cost.** Four aggregation queries per app per 900 s, each billed one read per 1000 matched
entries, the same as Python.

**Until it lands.** `appsstore.Usage` serves the two keys from Redis only and returns
`appscatalog.ErrUsageUncounted` on a miss, which the handler answers as `500` with reason
`usage_uncounted` (DESIGN.md departure A7). During a shared ramp Python refills the keys, so
the refusal is seen only for an app nobody has opened through Python in the last 15 minutes;
alone, Go cannot serve detail for a public app. This is the one thing that keeps the detail
route from being complete. The change on my side is one function in
`internal/adapters/appsstore/signals.go` and the two `SET … EX 900` writes.

**Not asked for.** A batched deletion-marker read: a list reads one marker per distinct
creator when the 30 s memory is cold, as Python does, so the cost is equal.
