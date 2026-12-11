# Request: the product-event sink

To: `gp-00-captain` (owner of the telemetry unit). From: `gp-17-appscatalog` (Slice 2a routes 6-7).

**What.** A port for `record_product_event(name, request=..., **props)` (`backend/utils/product_metrics.py:283`), called by enable and disable with `name=app_enabled` and `op=enable|disable` (`backend/routers/apps.py:2657`, `:2673`). It is fire-and-forget: an error is logged and never fails the route, as in Python.

**Until it lands.** Routes 6-7 do not mount: an event lost on every enable would change the product dashboard during a ramp.
