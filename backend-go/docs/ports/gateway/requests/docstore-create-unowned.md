# Request to `internal/platform/docstore`: a create for a document that has no owner

From lane gp-11. Python writes a ledger attempt for a request with no user (`user_uid` null)
with a plain `create` (`backend/database/llm_gateway_accounting.py:118-123`): there is no
deletion marker to consult because there is no account. `docstore` has only fenced writes,
and `Fenced` requires an owner equal to the caller's tenant.

Proposed:

```go
// CreateUnowned creates a document in a collection that is not under any tenant. It refuses
// a collection that is not in the allow-list the binary opened the store with, and any path
// under users/.
func (s *Store) CreateUnowned(ctx context.Context, live Live, ref Ref, value any) error
```

with `Config.UnownedCollections []string` (here: `llm_gateway_attempts`).

Until then the gateway unit counts such attempts as `unowned_unsupported` and writes
nothing (`TestAnUnattributedRequestIsServedAndItsLedgerGapIsCounted`). This is a ledger gap
relative to Python for unattributed traffic and must close before any cutover.
