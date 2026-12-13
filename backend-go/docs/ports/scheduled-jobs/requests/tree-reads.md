# Bound tree metadata and expose a scoped child read

**Partially fulfilled.** The adapter now uses `docstore.InTree` for both deletion paths. The metadata budget and scoped child read remain open.

In
`internal/platform/docstore/unowned.go`, `Tree.Descendants(200)` limits returned
documents. The walker still materializes all child collection IDs with
`Collections(ctx).GetAll()` and traverses missing parent documents.

Please page collection IDs and document references with an explicit read budget.
Distinguish an incomplete traversal from an empty tree so a limit can never authorize
a root delete. Cover deep orphan paths and many sibling collections in emulator tests.
Python uses recursive deletion, so a fixed list of child names would miss data.

Please also expose an in-transaction child read that rejects references outside the
tree. This would let the inbox pass validate status and completion time directly in
the delete snapshot without relying on the enqueue transaction writing the root.
