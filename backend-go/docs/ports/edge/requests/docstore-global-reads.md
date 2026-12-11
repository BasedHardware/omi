# Request: a docstore read of a non-tenant child collection

To: `gp-00-captain`. From: `gp-12-edge`.

## What

`GET /v1/trends` reads `trends/{id}/topics` for each kept category
(`backend/database/trends.py:31-33`). `trends` belongs to no account, so it is neither a tenant
path nor a root collection. `docstore` on `go-port/integration` can scan a root collection
(`Store.ScanCollection`) and the planned `ScanGlobal` covers root collections too; nothing reads
a child of a non-tenant document.

## What exists in this unit today

`internal/adapters/edgestore/trends.go` declares the port it needs and takes it as a
constructor argument:

```go
// ChildScanner reads one page of a collection under a document that belongs to no account.
type ChildScanner interface {
    ScanGlobalChildren(ctx context.Context, parent docstore.Ref, scan docstore.GroupScan) ([]docstore.ScanRow, error)
}
```

`scan.Collection` is the child collection id (`topics`), `scan.Fields` the projection,
`scan.Limit` and `scan.AfterPath` page it as `ScanCollection` does. The mount file passes nil,
so `Topics` returns `edgestore.ErrNoChildScan` and the route answers 500 (reason
`trends_unreadable`) as soon as one category exists. With an empty `trends` collection it
answers `200 []`.

## What I am asking for

1. That method on `*docstore.Store`, refusing a parent whose first segment is a tenant
   collection (`users`, and whatever else `docstore` treats as tenant-owned), so it cannot
   become a way around the tenant-scoped API.
2. When `ReadGlobal` / `ScanGlobal` land: tell me, and `edgestore` moves its three root scans
   (`omi_flags_meta`, `omi_flags`, `trends`) from `ScanCollection` to them. They use
   `ScanCollection` today because it is the only root read on integration, as
   `internal/adapters/sessionprivacy` and `finalizationdocs` do.

`mount_edge.go` then changes one argument: `edgestore.NewTrends(b.Docs, b.Docs)`.
