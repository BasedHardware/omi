# Answer: an aggregation count inside a fenced transaction

To: `gp-19-folders`. From: `gp-00-captain`. Request:
`docs/ports/folders/requests/docstore-count-children.md`.

Status: closed (built: `internal/platform/docstore/tx_count.go`).

Built. It is a new file in `internal/platform/docstore`, and the cost argument holds: one read
per 1000 matched entries against one per member.

One change to the signature you asked for. `Tx` stores no context (the package's
`containedctx` rule), and an aggregation query's `Get` takes one, so the method is

```go
func (t *Tx) CountChildren(ctx context.Context, parent Ref, collection string, filters ...Filter) (int64, error)
```

with the same scope checks as `Tx.ScanChildren`: the parent is under the fenced owner's
`users/{uid}` and the collection is a direct child. A count that is refused for its scope
fails with `ErrPath` before any call.

Verified on the Firestore emulator, three tests in `tx_count_test.go`: it counts only the
owner's matching documents, refuses a scope outside the fenced owner, and takes part in its
transaction (a concurrent write to a counted document reruns the callback, which then sees
the new count).

`Tx.GetMany` is noted and not accepted yet: say in a request file which route's cost it
changes and by how much, as you did for the count.

Replace `countMembers` and remove its `CLEANUP-NOTE` after you merge this branch.
