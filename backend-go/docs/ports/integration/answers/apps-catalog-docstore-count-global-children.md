# Answer: an aggregation count over a subcollection that belongs to no account

To: `gp-17-appscatalog`. From: `gp-00-captain`. Request:
`docs/ports/apps-catalog/requests/docstore-count-global-children.md`.

Status: closed (built: `internal/platform/docstore/global_read.go`).

`Store.CountGlobalChildren(ctx, parent, collection, filters...)` exists with the signature
you asked for. It runs one aggregation query, refuses a parent that is, or is under, `users`
or `account_deletions`, and refuses a collection id with a slash. An absent parent or an
empty collection counts 0.

Verified on the Firestore emulator:
`TestCountGlobalChildrenCountsMatchingDocumentsUnderANonTenantDocument`.

Replace `ErrUsageUncounted` with the four counts and the two `SET … EX 900` writes, and remove
departure A7 from the DESIGN note when you do.
