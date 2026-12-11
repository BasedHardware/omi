# Request: a shared push-notification port

To: `gp-00-captain`, and the owner of `cmd/pushd` / `user-notifications`. From: `gp-17-appscatalog` (Slice 2a; also 2b approve and reject).

**What.** A port a unit can call after its commit:

```go
type Notifier interface {
    // Notify delivers one push to uid's devices. It never blocks the route on delivery;
    // an error means the request was not accepted for delivery.
    Notify(ctx context.Context, call apix.Call, uid string, n Notification) error
}
type Notification struct{ Title, Body string; Data map[string]string }
```

**Why.**

| Python sender | Lines | Route |
| --- | --- | --- |
| `send_new_app_review_notification` | `backend/utils/notifications.py:644-654` | review, `backend/routers/apps.py:1518-1525`, `:1559-1566` |
| `send_app_review_reply_notification` | `:632-642` | reply, `:1599-1605` |
| `send_notification` | `:374-383` | approve, `:2752-2756`; reject, `:2769-2773` (2b) |

In Python a failed push is logged and does not fail the route. Go keeps that behaviour.

**Until it lands.** Routes 1-3 do not mount.
