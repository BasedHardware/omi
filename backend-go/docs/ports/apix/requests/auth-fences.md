# Request: decide who ports the three fences inside Python's user-auth dependency

To: `gp-00-captain`. From: `gp-01-apix`.

## What

Python's `get_current_user_uid` (`backend/utils/other/endpoints.py:339-409`) does more than identify the caller. After the token check and the deletion gate it runs three fences that can refuse the request, and whose production state this lane could not read:

| Fence | Python | Refusal |
| --- | --- | --- |
| Account cutover | `_enforce_cutover_http_if_request` `:246-261`, on when `cutover_enforcement_enabled()` | set by `utils/account_cutover/access.py` |
| Directory plane resolution | `_resolve_request_plane_or_503` `:57-68`, on when `DIRECTORY_ROUTING_MODE` is not `off` | `503 {"detail":{"code":"directory_routing_unavailable","retryable":true}}` |
| BYOK enrolment validation | `validate_byok_request` `:398`, does work only when BYOK headers are present | set by `utils/byok.py` |

The shell ports none of them. `apix` has the seam: an `Authenticator` may refuse with any shell reason and any status, so the Firebase authenticator that `cmd/apid` wires can run them. It has no implementation and no port for them.

## Why it is a request

Each needs state the shell does not own (cutover records, the directory, BYOK fingerprints), so each is an adapter, and adapters outside `apigate` and `apiratelimit` are not this lane's. If cutover or directory routing is on in production, a Go unit that serves a user route without them is weaker than Python.

## What I am asking for

1. A decision per fence: ported (by which lane, as which adapter), or recorded as off in production with the values file as evidence.
2. If ported: they sit behind the `AuthFirebaseUser` authenticator in `cmd/apid`, composed there. If the captain prefers a shell step, the signature I would add is one more port beside `Gate`:

```go
// Fence refuses a request for a tenant for a reason the shell does not own.
type Fence interface {
    Admit(ctx context.Context, tenant string, in Input) *Error
}
```

with `New` taking `fences []Fence`, run after the deletion gate and before the limiter.

Until this is decided, `DESIGN.md` lists the three under "not dead, and not ported in this lane".
