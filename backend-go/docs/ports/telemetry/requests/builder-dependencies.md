# Request: the process metrics registry from apid's builder

To: `gp-00-captain`. From: `gp-14-telemetry`.

`cmd/apid/mount_telemetry.go` builds the unit from `builder` (`Docs`, `Redis`, `Clock`, one
`Env` key). One dependency the unit needs is not on the builder.

The unit registers its own series (fleet families, the ingest counter, home rows, product
events; all listed in the DESIGN note with their bounds). `main.go` creates the registry
inside `serve` and gives it only to `apix.New`. The mount file therefore registers on a
`prometheus.NewRegistry()` of its own, and nothing scrapes it.

Asking for `builder.Metrics prometheus.Registerer`, nil in the print modes (the mount file
keeps a private registry when it is nil). The fleet families are 7,207 series at the
registry's bound; that does not count against `APID_MAX_SERIES`, which budgets the shell's
request series.

## Not asked for

A product-event sender (PostHog) and the maintenance-notice rule are the unit's own ports
with off-state adapters today (`NewProductEvents(nil, …)`, `NoNotices`); see
`omi-flags-port.md` for the second.
