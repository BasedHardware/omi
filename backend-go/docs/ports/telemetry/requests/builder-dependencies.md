# Request: two more things from apid's builder

To: `gp-00-captain`. From: `gp-14-telemetry`.

`cmd/apid/mount_telemetry.go` builds the unit from `builder`. Two dependencies the unit
needs are not on the builder, so the mount file fills them with an off state.

## 1. A reader for documents that belong to no tenant

`telemetrystore.New(docs, read, clock)` takes a `Lookup`:

```go
type Lookup interface {
    Lookup(ctx context.Context, refs []docstore.Ref) ([]docstore.Snapshot, error)
}
```

`*docstore.Reader` satisfies it, and the adapter's emulator tests use one. Opening a
reader is I/O, which a mount function may not do, and the builder has only `Docs`. The
mount file passes `nil`, so in a served apid the aggregates route, the single-announcement
read and the pending list answer `503`, and the CSAT configuration is always the default.

Either of these fixes it: `builder.Reads *docstore.Reader`, or the `Store.ReadGlobal` the
integration DESIGN note describes (the adapter then wraps `b.Docs` and the parameter goes
away). I will adapt to whichever lands.

## 2. The process metrics registry

The unit registers its own series (fleet families, the ingest counter, home rows, product
events; all listed in the DESIGN note with their bounds). `main.go` creates the registry
inside `serve` and gives it only to `apix.New`. The mount file therefore registers on
`prometheus.NewRegistry()` of its own, and nothing scrapes it.

Asking for `builder.Metrics prometheus.Registerer`, nil-safe in the print modes (the
adapter's `NewMetrics` needs a non-nil registerer; the mount file can keep a private one
when it is nil). The fleet families are 7,207 series at the registry's bound; that does not
count against `APID_MAX_SERIES`, which budgets the shell's request series.

## Not asked for

A product-event sender (PostHog) and the maintenance-notice rule are the unit's own ports
with off-state adapters today (`NewProductEvents(nil, …)`, `NoNotices`); see
`omi-flags-port.md` for the second.
