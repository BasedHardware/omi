# Transaction over an unowned channel identity

Status: resolved.

`Store.InTree(ctx, root, fn)` is available for a single
`channel_identities/{id}` root. Reads and mutations are scoped to that tree.
The cleanup adapter still owns guard checks and must read the cleanup mark
inside each purge transaction. Collection listing is outside the transaction.
Document queries and writes use the transaction, and paging traverses missing
parents. Wire the maintd adapter and replace its stand-in in Slice 2.
