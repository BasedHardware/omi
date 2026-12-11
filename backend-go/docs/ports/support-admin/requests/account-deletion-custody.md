# Request: target-account state and erasure coverage for operator data

From lane `gp-40-support-admin`, 2026-12-11. For: the account-deletion owner and `gp-01-apix` (G2).

## 1. A target-state read

Operator routes act on a *target* uid that is not the principal's tenant. So the shell's deletion gate does not cover them (`internal/platform/apix/policy.go:110-125`). The unit needs one read port on the target's directory plane:

```go
type TargetState struct {
    UserExists      bool
    DeletionBlocks  bool // account_deletions/{uid} blocks user work, as backend/database/account_deletion_marker.py:79 decides
    LegalHoldActive bool // backend/database/legal_holds.py read_legal_hold(...).active
}
ReadTarget(ctx context.Context, uid TargetUID) (TargetState, error)
```

Writes also need the marker read inside their transaction, the way the fenced user writes in `docs/ports/users/DESIGN.md` do it.

## 2. G2 for a target uid

`backend/utils/other/endpoints.py:57-68` resolves the *caller's* plane. Operator routes must resolve the *target's* plane with the same resolver. These routes take no traffic until G2 is ported or shown to be off in production (`docs/ports/README.md`).

## 3. Erasure coverage

At `a09850cd62d`, no reference to these stores turned up in `backend/services/users/account_deletion.py` or `backend/database/account_deletion_policy.py`. Please confirm whether account deletion erases each of them, or record why it keeps them:

| Store | Holds |
| --- | --- |
| top-level `feedback_events/*` | `uid`, user `comment` |
| `feedback_reports/{date}` | uids and comments inside entries |
| private bucket `diagnostics/{uid}/*` and `diagnostics/tickets/*` | device bundles, uid index |
| `support_audit_log/*` | `target_uid`, email digest |
| `support_actions/*` | args digest; Go adds `target_uid` |
| `users/{uid}/fair_use_state`, `users/{uid}/fair_use_events` | stage, classifier evidence |

Also state the retention for the two audit collections. The Go audit record follows that ruling.
