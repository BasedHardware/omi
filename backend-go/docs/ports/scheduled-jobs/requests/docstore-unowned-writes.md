# Request to `internal/platform/docstore`: a transaction over a document no account owns

From lane `gp-18-scheduledjobs` (unit `scheduled-jobs`), 2026-12-10. Until this lands, `maintd messaging-cleanup` deletes expired proofs and waitlist entries only; its identities and inbox passes fail closed with cause `messaging_cleanup_rejected` and delete nothing (`internal/adapters/messagingstore/unowned.go`, `NotYet`).

## What

One new method on `*docstore.Store` and one new type, in a new file `internal/platform/docstore/unowned.go`:

```go
// UnownedRoots are the root collections whose documents belong to no account. A document
// there is written before any account exists for it (an unknown sender), so no deletion
// marker can fence it.
//
// Adding a collection here is a review decision: the reviewer checks that no document in
// it, or below it, holds one account's data.
func UnownedRoots() []string { return []string{"channel_identities"} }

// InTree runs fn in one transaction confined to root and its descendants. root must be a
// document directly in one of UnownedRoots; anything else is ErrPath. live is checked
// before the transaction and again before the commit, exactly as in Fenced. Firestore may
// run fn more than once, so fn must be safe to repeat, and reads come before writes.
func (s *Store) InTree(ctx context.Context, live Live, root Ref, fn func(*Tree) error) error

// Tree is one transaction over a root document and its descendants.
type Tree struct{ /* store, tx, root */ }

// Root reads the root document into dst and reports whether it exists.
func (t *Tree) Root(dst any) (bool, error)

// HasChildMatching reports whether a direct child collection of the root holds a document
// matching every filter. It reads at most one document.
func (t *Tree) HasChildMatching(collection string, filters ...Filter) (bool, error)

// Descendants returns up to limit (1..500) documents below the root, at any depth, in path
// order. It lists documents that exist; a missing parent with existing children still
// yields the children.
func (t *Tree) Descendants(limit int) ([]Ref, error)

// Update changes fields of the root document, which must exist.
func (t *Tree) Update(fields map[string]any) error

// Delete removes the root document or one of its descendants. Any other path is ErrPath.
func (t *Tree) Delete(ref Ref) error
```

`live` here is the queue guard of the job, with no tenant check: the document has no owner for `live.Tenant()` to match. If docstore's owner prefers, `Live` can be narrowed to `interface{ Err() error }` for this method.

The adapter's own interface (`messagingstore.Unowned`, `messagingstore.Tree`) has the same methods without `live`, because the adapter checks its guard before each call. A three-line wrapper in `cmd/maintd` adapts one to the other; nothing else in this lane's code changes.

## Why

`channel_identities/{provider:hash}` and its `inbox`, `outbox`, `turns` and `dedup` subcollections are written for a sender Omi has never linked to an account (`backend/database/messaging.py:317-373`). The retention cleanup must:

1. re-read the identity, check it is still inactive, unlinked, silent since the cutoff and has no running inbox row, and set `cleanup_pending`, all in one transaction (`backend/database/messaging.py:861-875`), because a message can arrive between the scan and the delete;
2. delete the subtree, then the document (`:876`), in pages, re-reading the mark in each page's transaction so a sender who writes again stops the purge;
3. delete one completed inbox row (`:882-883`).

docstore today offers `Fenced` (an owner is required and its marker is read), `UpdateMaintenance` (`maintenance/{id}` only) and no listing of descendants. `Fenced` cannot be used with a made-up owner: it would read a marker that means nothing and would make "every write is fenced on its owner" false in the one place a reader looks for it.

Why docstore and not the adapter: only `internal/platform/docstore` may import the Firestore client (`tools/archcheck`), and the allow-list of unowned roots is the kind of rule that must have one home.

## Smallest implementation that is enough

- `InTree`: `live.Err()`, validate `root` (two segments, first in `UnownedRoots`), `client.RunTransaction`, `live.Err()` again before returning nil from the transaction function, and the same error classification as `fenced`.
- `Descendants`: a breadth-first walk that calls `DocumentRef.Collections` and, per collection, `tx.Documents(collection.Limit(remaining))`; listing collections is not transactional in Firestore, which is acceptable because the purge only runs while the root carries `cleanup_pending`, and the writers refuse to add a child while the mark is set (`messaging.py:183,344-345`).
- No privacy-token note (`notePrivacyWrite`): these documents are not under an account.

## Test the owner can copy

`internal/adapters/messagingstore/emulator_test.go` has `emulatorTree`, a non-transactional stand-in over `docstoretest.Bench.Raw` with the same five methods, and `messagingstore_test.go` drives it through an interrupted purge, a re-created identity and a running inbox row. When `InTree` exists, those tests switch to it unchanged and the stand-in is deleted; the one thing they cannot show today is the transaction retrying against a concurrent sender write.
