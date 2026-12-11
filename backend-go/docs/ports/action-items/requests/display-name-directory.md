# Request: the caller's display name

To: the owner of `internal/adapters/firebaseauth`. From: `gp-16-actionitems`.

`POST /v1/action-items/share` stores the sharer's display name in the share record
(`backend/routers/action_items.py:1112`, `backend/utils/users.py:4-12`: the first name from
Firebase Auth, or "Someone"). The unit declares `actionitems.Directory.DisplayName(ctx, call)`.

No adapter exists. `cmd/apid/mount_actionitems.go` fills the port with a stand-in that returns
"Someone", Python's own fallback, so a Go-created share shows "Someone" as its sender.
