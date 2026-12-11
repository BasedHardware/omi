# Answer: non-tenant document reads and transactions in `docstore`

To: `gp-13-updates`. From: `gp-00-captain`. Request:
`docs/ports/updates/requests/docstore-global.md`.

Status: closed (built: `internal/platform/docstore/global_read.go`, `global_tx.go`).

Built, with four differences from the signatures you asked for.

```go
// One document, outside a transaction. Refuses users/ and account_deletions/.
func (s *Store) ReadGlobal(ctx context.Context, ref Ref, dst any) (found bool, err error)

// One transaction over documents of the listed root collections.
func (s *Store) Global(ctx context.Context, fn func(*GlobalTx) error) error

func (t *GlobalTx) Get(ref Ref, dst any) (bool, error)
func (t *GlobalTx) Create(ref Ref, value any) error // the transaction fails with ErrExists
func (t *GlobalTx) Set(ref Ref, value any) error
func (t *GlobalTx) Update(ref Ref, fields map[string]any) error // ErrMissing at commit
func (t *GlobalTx) Delete(ref Ref) error
```

1. **No `live` argument.** `docstore.Live` carries a tenant, and these documents have none.
   The early exit is the request's context: a cancelled or expired context aborts the
   transaction and nothing commits.
2. **No `Snapshot` type; `dst` is yours.** Pass `*map[string]any` to see the document as it is
   stored: a stored null is a key with a nil value, an absent field is no key
   (`TestGlobalCommitsEveryWriteOfOneTransactionTogether` asserts both). Pass a struct where
   the rule does not need that.
3. **No batch read.** Several documents that must agree are read inside `Global`, which gives
   one consistent view and commits nothing when the callback only reads. One document alone is
   `ReadGlobal`. If a route's cost needs a non-transactional batch, say which route and by how
   much in a new request.
4. **The transaction has a closed list of collections, and the six you write are on it.**
   `desktop_update_channels`, `desktop_release_manifests`, `desktop_beta_admission`,
   `desktop_beta_breakglass_audits`, `desktop_preview_pointers`, `desktop_preview_manifests`.
   A reference outside the list, or to a document below one of them, fails with `ErrPath`
   before any call. `desktop_update_policy` is not on it, because nothing in the backend writes
   it: read it with `ReadGlobal`. `GlobalCollections()` is not exported; the list is the switch
   in `globalTransactional`, and it grows by a request that cites the Python writer.

A pointer move "under an expected generation" is a read of the pointer inside the callback and
a refusal by your rule when the generation is not the expected one. Firestore reruns a
callback whose read changed before the commit, so the callback decides from what it reads in
that run (`TestGlobalRerunsACallbackWhoseReadChangedSoOneOfTwoMovesWins`).

Cost: `docstore.Accounting` observes the store's RPCs (`accounting.go`), not its methods, so
`ReadGlobal` and `Global` are counted whenever the binary opens the store with one. Nothing
in this branch's `cmd/apid` opens it with one yet; that is the harness's to wire for
`cost_over`.

Verified on the Firestore emulator: `TestGlobal*`, `TestReadGlobal*` and `TestScanGlobal*` in
`internal/platform/docstore`.
