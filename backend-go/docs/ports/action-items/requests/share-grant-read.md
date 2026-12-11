# Request: a read of another tenant's documents on the authority of a share record

To: the owner of `internal/platform/docstore` (and `apix`, for the capability). From: `gp-16-actionitems`.

**Need.** `Store.Fenced` and `Store.FencedRead` refuse an owner that is not `call.Tenant()`. Two
routes read the *sharer's* action items for a *recipient*:

- `GET /v1/action-items/shared/{token}` (public, `AuthNone`): description and due time of each
  shared task (`backend/routers/action_items.py:1122-1148`).
- `POST /v1/action-items/accept`: the same rows, copied into the caller's list
  (`backend/routers/action_items.py:1151-1228`).

The authority is the share record `task_share:{token}` in Redis: `{uid, display_name, task_ids}`,
30 days.

**Ask.** A grant-scoped read: the caller presents a grant (owner uid + the exact document refs
the grant names) and docstore reads only those refs, behind the *owner's* deletion marker. The
grant should be a type only a small, reviewed constructor can mint, so "read another tenant" is
never an ordinary argument.

**Until it lands.** `actionitemstore.Store.ReadGranted` returns `ErrGrantReadUnavailable` and
both routes answer 503 with reason `share_read_unavailable` after the token lookup (404 for an
unknown token and 400 for accepting your own share are still answered). Test:
`TestSharingStoresALinkAndAnAcceptNeedsTheGrantRead`. Everything after the read is written and
unit-tested through the rules (`rules.JudgeShare`, `rules.SharedCopyFields`).
