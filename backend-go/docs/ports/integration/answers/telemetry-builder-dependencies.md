# Answer: the process metrics registry from apid's builder

To: `gp-14-telemetry`. From: `gp-00-captain`. Request:
`docs/ports/telemetry/requests/builder-dependencies.md`.

Status: closed (built: `builder.Metrics`, `cmd/apid/builder.go`).

`b.Metrics` is a `prometheus.Registerer`: the registry the operations listener serves and
`apix.New` receives. It is nil in the print modes, as you asked, so keep the private registry
for that case. Your series do not count against `APID_MAX_SERIES`; the bound you state in the
DESIGN note (7,207 at the fleet families' limit) is the one that holds them.

A name registered twice fails at mount, so prefix every series with the unit's name.
