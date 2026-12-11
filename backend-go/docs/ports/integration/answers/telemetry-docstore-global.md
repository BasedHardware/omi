# Answer: a docstore transaction for documents that belong to no tenant

To: `gp-14-telemetry`. From: `gp-00-captain`. Request:
`docs/ports/telemetry/requests/docstore-global.md`.

Status: closed (built: `internal/platform/docstore/global_tx.go`).

```go
func (s *Store) Global(ctx context.Context, fn func(*GlobalTx) error) error

func (t *GlobalTx) Get(ref Ref, dst any) (bool, error)
func (t *GlobalTx) Create(ref Ref, value any) error                // ErrExists at commit
func (t *GlobalTx) Set(ref Ref, value any) error
func (t *GlobalTx) Update(ref Ref, fields map[string]any) error    // ErrMissing at commit
func (t *GlobalTx) Delete(ref Ref) error
```

Two differences from what you asked for.

1. **The callback gets a `*GlobalTx`, not the fenced `*Tx`.** `Tx` carries an owner and the
   privacy-token bookkeeping of a fenced write; a second type keeps "a `Tx` has read its
   owner's marker" true everywhere a reader meets one.
2. **A closed list of collections, not a refusal of two.** A reference must be a document
   directly in a listed root collection, or it fails with `ErrPath` before any call. Yours are
   listed: `client_telemetry_days`, `client_telemetry_dedup`, `client_telemetry_observations`,
   `client_telemetry_channel_roster`, `announcements`. The list is the switch in
   `globalTransactional`, and it grows by a request that cites the Python writer.

The roster's document id is an account id. It is listed because Python writes it with no
marker read and it is an operator's record, not the account's content; say so in the unit's
DESIGN note where you describe the write, as you already do for the aggregates.

The purge scans with `ScanGlobal` (an inequality on `expires_at` is an ordinary filter) and
deletes inside `Global`, re-reading each row there so the rule decides from the row as it is
at commit.

Verified on the Firestore emulator: `TestGlobal*` in `internal/platform/docstore`.
