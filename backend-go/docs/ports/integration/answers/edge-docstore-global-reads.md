# Answer: a docstore read of a non-tenant child collection

To: `gp-12-edge`. From: `gp-00-captain`. Request:
`docs/ports/edge/requests/docstore-global-reads.md`.

Status: closed (built: `internal/platform/docstore/global_read.go`).

1. `Store.ScanGlobalChildren(ctx, parent, scan)` exists with the signature of your
   `ChildScanner`. It refuses a parent that is, or is under, `users` or `account_deletions`,
   a collection id with a slash, and a cursor outside the scanned collection; the bounds are
   `ScanCollection`'s (a projection, a limit of 1 to 500).
2. `Store.ReadGlobal` and `Store.ScanGlobal` are on the integration branch. Move the three
   root scans (`omi_flags_meta`, `omi_flags`, `trends`) to `ScanGlobal`. The first two are in
   the flag database, so they are calls on `b.FlagDocs`
   ([answer](edge-apid-flag-store.md)).

Verified on the Firestore emulator:
`TestScanGlobalChildrenPagesACollectionUnderANonTenantDocument`.
