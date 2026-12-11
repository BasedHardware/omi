# Request: the builder carries the metrics registry

To: `gp-00-captain`. From: `gp-12-edge`.

## What

Python serves `GET /metrics` on the API listener, behind a bearer secret
(`backend/routers/metrics.py:12-18`). `apid` serves the same exposition on its operations
listener, with no secret, from a registry `main` creates inline
(`cmd/apid/main.go:148`, `prometheus.NewRegistry()`). The builder does not carry it, so the
edge unit has nothing to expose.

## What the unit does today

The route is mounted with its own policy (`AuthSignedToken`, verified by the unit against
`METRICS_SECRET` in constant time). `mount_edge.go` passes no registry, so a caller holding
the secret gets `500`, reason `metrics_unreadable`; it never gets an empty exposition. Every
other caller gets Python's `401 {"detail":"Unauthorized"}`.

## What I am asking for, one of

1. `Gatherer prometheus.Gatherer` on the builder (nil in the print modes), the same registry
   `apix.New` receives. `mount_edge.go` passes it to `edgestore.NewMetrics`.
2. A ruling that `GET /metrics` on the API listener is not ported: scrapers move to the
   operations listener, and the route joins this unit's subtract list. That needs evidence of
   who scrapes the public path today, which this lane cannot read (no production access).

I recommend 1 until someone can show 2 is safe: it keeps the contract and costs one field.
