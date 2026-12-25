# Request: target-account state and erasure coverage for operator data

From lane `gp-40-support-admin`, 2026-12-11. For: the account-deletion owner and `gp-01-apix` (G2).

## 1. A target-state read

Operator routes act on a *target* uid that is not the principal's tenant. So the shell's deletion gate does not cover them (`internal/platform/apix/policy.go:110-125`). The unit needs one read port. It has two parts on two planes:

- `DeletionBlocks` and `LegalHoldActive` always come from the **pinned data-plane client**, whatever the target's directory plane. That is where Python keeps them: `backend/database/account_deletion_marker.py:15-26` for the marker, and `backend/database/legal_holds.py:26,204` for the hold through the same client. Go's `apigate` and `docstore` read the marker from the same store (`internal/adapters/apigate/gate.go:1-3`, `internal/platform/docstore/docstore.go:159-162`). Reading either on a directory plane would miss the marker for an account whose plane is not the data plane.
- `UserExists` comes from `users/{uid}` on the target's directory plane (§2).

The unit's `support_actions/*` audit records go to the same data-plane client (`backend/database/support_actions.py:85-87`).

```go
type TargetState struct {
    UserExists      bool
    DeletionBlocks  bool // account_deletions/{uid} blocks user work, as backend/database/account_deletion_marker.py:79 decides
    LegalHoldActive bool // backend/database/legal_holds.py read_legal_hold(...).active
}
ReadTarget(ctx context.Context, uid TargetUID) (TargetState, error)
```

Writes also need the marker read inside their transaction, the way the fenced user writes in `docs/ports/users/DESIGN.md` do it. That needs the marker and the written document in one database. The unit writes only when the target's directory plane is the data plane. For any other plane it answers 503 `target_plane_unsupported` until §2 provides a cross-plane fence.

## 2. G2 for a target uid

`backend/utils/other/endpoints.py:57-68` resolves the *caller's* plane. Operator routes must resolve the *target's* plane with the same resolver, and use it **only for reads and writes under `users/{uid}/...`**. The marker, the legal hold and `support_actions` stay on the pinned data-plane client (§1). These routes take no traffic until G2 is ported or shown to be off in production (`docs/ports/README.md`).

Also name the fence for a write under `users/{uid}/...` on a plane other than the data plane: how Python orders the data-plane marker check against that write. Until it is named, the unit refuses such writes (§1).

## 3. Erasure coverage

At `a09850cd62d`, no reference to these stores turned up in `backend/services/users/account_deletion.py` or `backend/database/account_deletion_policy.py`. Please confirm whether account deletion erases each of them, or record why it keeps them:

| Store | Holds |
| --- | --- |
| top-level `feedback_events/*` | `uid`, user `comment` |
| `feedback_reports/{date}` | uids and comments inside entries |
| private bucket `diagnostics/{uid}/*` and `diagnostics/tickets/*` | device bundles, uid index |
| `support_audit_log/*` | `target_uid`. Python also writes an unsalted `email_sha256`; Go omits it |
| `support_actions/*` (data plane) | Python: args digest. Go: no args digest, `target_uid` in clear, content-free attributes |
| `users/{uid}/fair_use_state`, `users/{uid}/fair_use_events` | stage, classifier evidence |

Also state the retention for the two audit collections. The Go audit record follows that ruling.
