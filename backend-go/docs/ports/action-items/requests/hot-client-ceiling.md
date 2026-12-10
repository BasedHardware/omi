# Request: the second list ceiling for the stale Windows build

To: `gp-01-apix` (the limiter). From: `gp-16-actionitems`.

`GET /v1/action-items` has two rate limits in Python. The first, `action_items:list` (12/min per
uid), is the route's policy and the shell enforces it. The second applies only to callers whose
User-Agent is the exact build `omi-windows/1.0.0`: bucket `action_items:list_hot_client`, key
`{uid}:stale_windows`, default 4/min (`ACTION_ITEMS_LIST_HOT_CLIENT_MAX`), fail open, 429 with
`Retry-After`, `X-RateLimit-Limit` and `X-RateLimit-Remaining: 0`
(`backend/utils/action_items_list_guard.py`).

A route's `Policy` holds one `RateLimit`, and a unit cannot reach the limiter. The unit declares
`actionitems.Throttle.HotClient(ctx, call) (allowed, retryAfter, limit)` and answers the 429
itself. No adapter exists; `cmd/apid/mount_actionitems.go` fills the port with a stand-in that
always allows (what Python does when Redis cannot answer).

**Ask.** Either a second, conditional limit in `Policy`, or the limiter exposed as an adapter
this port can use with Python's key and window. Test of the unit's side:
`TestOnlyTheStaleWindowsBuildIsThrottledOrRefused`.
