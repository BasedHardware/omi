# Request: the process metrics registry from apid's builder, and a global point read

To: `gp-00-captain`. From: `gp-14-telemetry`.

`cmd/apid/mount_telemetry.go` builds the unit from `builder` (`Docs`, `Redis`, `Clock`, one
`Env` key). Two things would make it better; neither blocks mounting.

## 1. The process metrics registry

The unit registers its own series (fleet families, the ingest counter, home rows, product
events; all listed in the DESIGN note with their bounds). `main.go` creates the registry
inside `serve` and gives it only to `apix.New`. The mount file therefore registers on a
`prometheus.NewRegistry()` of its own, and nothing scrapes it.

Asking for `builder.Metrics prometheus.Registerer`, nil in the print modes (the mount file
keeps a private registry when it is nil). The fleet families are 7,207 series at the
registry's bound; that does not count against `APID_MAX_SERIES`, which budgets the shell's
request series.

## 2. A point read for a document with no tenant

`archcheck` reserves `docstore.Reader` to two adapters, and `Store` has no global point
read on the integration branch, so the adapter reads a single global document with a
bounded equality query on the field Python stores equal to the document id
(`telemetrystore.Store.row`: `client_telemetry_days.day`, `client_telemetry_channel_roster.owner`,
`announcements.id`). Same document reads, more round trips: the aggregates route makes one
query per day, one per day's shards and one per roster actor where Python makes two batched
gets.

The integration DESIGN note describes `Store.ReadGlobal`. When it lands, with a batch form
if possible (`ReadGlobal(ctx, refs ...Ref)`), `row` becomes that call and the
hand-edited-document fallback in `Store.Get` goes away.

## Not asked for

A product-event sender (PostHog) and the maintenance-notice rule are the unit's own ports
with off-state adapters today (`NewProductEvents(nil, …)`, `NoNotices`); see
`omi-flags-port.md` for the second.
