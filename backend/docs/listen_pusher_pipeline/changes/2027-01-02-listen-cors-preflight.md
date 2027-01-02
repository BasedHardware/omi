# Listen slot lookup with Python CORS

Pusher deploys [stopped before rollout](https://github.com/BasedHardware/omi/actions/runs/53315852571)
because the Listen resolver counted apid's OPTIONS preflight as a WebSocket route.
The resolver now skips the single OPTIONS match on `/` routed directly to Python.
A GET, extra qualifier, different backend or weighted preflight still blocks the plan.
Only read-only lookup may exclude the independent listend relay.

The change takes effect when deploy jobs check out the updated script. It requires
no flag, URL map change or client update. [Route tests](../../../tests/unit/test_listen_canary_routes.py)
cover slot selection, promotion and rollback.
