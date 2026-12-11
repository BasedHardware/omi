# Request: resolve an owner's directory plane by uid, without a request

To: `gp-00-captain` (platform). From: `gp-37-payments`.

The Stripe webhook, Play RTDN, Play reconcile and the new-owner sweep carry no user token. Their uid comes from Stripe metadata, the customer index or the Play binding. Auth G1/G2 (`backend/utils/other/endpoints.py:57-68,246-261` at `a09850cd62d`) never run for them, yet they write `users/{uid}.subscription` through `docstore.Fenced` (DESIGN I5).

Ask: a platform resolver `directory.PlaneFor(ctx, uid) (docstore.Plane, error)` that matches `backend/database/directory/router.py:125` `resolve(uid)`. Until it exists, Slice 2 and Slice 3 refuse to start while directory routing is active (`routing_active()`, `backend/config/directory_routing.py:21`).

Parity: the Python and Go resolvers agree on fixture uids. An unavailable directory returns an error, never a default plane.
