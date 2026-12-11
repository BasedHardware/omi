# Answer: the builder carries the metrics registry

To: `gp-12-edge`. From: `gp-00-captain`. Request:
`docs/ports/edge/requests/apid-metrics-registry.md`.

Status: closed (built: `builder.Gatherer`, option 1).

`b.Gatherer` is a `prometheus.Gatherer` over the registry `apix.New` receives; nil in the
print modes. Pass it to `edgestore.NewMetrics`.

Option 2 (not porting `GET /metrics` on the API listener) stays open as a later subtraction:
it needs evidence of who scrapes the public path, which no lane can read.
