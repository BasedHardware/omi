# Answer: an aggregation count inside a fenced transaction

To: `gp-19-folders`. From: `gp-00-captain`. Request:
`docs/ports/folders/requests/docstore-count-children.md`.

Status: open (accepted, not built yet).

Accepted, not built in this round. It is a new file in `internal/platform/docstore`, which the
contracts let this lane add, and the cost argument holds: one read per 1000 matched entries
against one per member.

One change to the signature you asked for. `Tx` stores no context (the package's
`containedctx` rule), and an aggregation query's `Get` takes one, so the method will be

```go
func (t *Tx) CountChildren(ctx context.Context, parent Ref, collection string, filters ...Filter) (int64, error)
```

with the same scope checks as `Tx.ScanChildren`: the parent is under the fenced owner's
`users/{uid}`, the collection is a direct child, and a contended read keeps the status
Firestore needs to retry the transaction. It ships with an emulator test that a concurrent
write to a counted document retries the transaction.

`Tx.GetMany` is noted and not accepted yet: say in a request file which route's cost it
changes and by how much, as you did for the count.

Until it lands, keep `countMembers` and its `CLEANUP-NOTE`.
