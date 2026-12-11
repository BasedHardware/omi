# Register the authsession parity unit

To the Captain and Wave 0 harness owner. Base `f310f4d4638f`.

Add `"authsession": mountAuthSession` to the factory map in
`backend-go/cmd/parityd/main.go`. The lane owns `unit_authsession.go`.
The Round 11 map has no registration function and lint rejects `init`.

The factory should mount `authsession.Unit` through `k.Serve` with
`apitest.OpenGate{}` and `apitest.Unlimited{}`, the real
`authsessionstore.New(k.Redis, rules.DefaultSchemes())`, and an
`authsession.IDs` adapter whose `New` returns `k.IDs.UUID()`. Point
`oauthproviders.Endpoints` at the loopback bases in `k.Providers`:
`oauth.google.token` plus `/token`, `oauth.apple.token` plus
`/auth/token`, and `firebase.signin` as the Identity Toolkit origin.
Missing lanes must fail closed instead of falling back to public origins.
Use the same synthetic OAuth config and signing material in Go and Python.

In `parity/units.json`, declare the five routes from `authsession.Unit`
and register the rules named by its fixtures. The Round 11 entry has
empty `routes` and `rules` arrays, so a zero uncovered count on this base
does not establish rule coverage. Track `backend/database/redis_db.py`,
`backend/utils/http_client.py` and the two auth page templates together
with `backend/routers/auth.py` for golden drift.

Each of the missing registration and the recorder changes in
[Signed effects](harness-signed-effects.md) blocks full replay.
