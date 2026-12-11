# Request: a docstore read of a non-tenant child collection

To: `gp-00-captain`. From: `gp-12-edge`.

## What

`GET /v1/trends` reads `trends/{id}/topics` for each kept category
(`backend/database/trends.py:31-33`). `trends` belongs to no account, so it is not a tenant
path, and `topics` is not a root collection. `docstore.ReadGlobal` reads one document and
`ScanGlobal` scans a root collection (`internal/platform/docstore/global_read.go`); nothing
reads a collection under a non-tenant document. A collection-group query on `topics` is not an
answer: it would reach any collection of that name, including one under a tenant.

## What exists in this unit today

`internal/adapters/edgestore` reads the flag state document with `ReadGlobal` and the
`omi_flags` and `trends` collections with `ScanGlobal`. For the topics it declares the port it
needs and takes it as a constructor argument:

```go
// ChildScanner reads one page of a collection under a document that belongs to no account.
type ChildScanner interface {
    ScanGlobalChildren(ctx context.Context, parent docstore.Ref, scan docstore.GroupScan) ([]docstore.ScanRow, error)
}
```

`scan.Collection` is the child collection id (`topics`), `scan.Fields` the projection,
`scan.Limit` and `scan.AfterPath` page it as `ScanGlobal` does. The mount file passes nil, so
`Topics` returns `edgestore.ErrNoChildScan` and the route answers 500 (reason
`trends_unreadable`) as soon as one category exists. With an empty `trends` collection it
answers `200 []`.

## What I am asking for

That method on `*docstore.Store`, in `global_read.go`, with the same refusals as its
neighbours: a parent under `users` or `account_deletions` is `ErrPath`, and a cursor must name
a document of the scanned child collection.

`mount_edge.go` then changes one argument: `edgestore.NewTrends(b.Docs, b.Docs)`.
