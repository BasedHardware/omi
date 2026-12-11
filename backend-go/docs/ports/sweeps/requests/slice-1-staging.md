# Round 13 handoff for the Captain

S6 is staged as the `error_class_sweep` kind under `backend-go/internal/errclassmaint`.
Add that prefix to the `gp-46-sweeps` row in `lanes.tsv` and the corresponding
`sweeps` scope in the parity registry.

## Wire `maintd error-class-sweep`

- Register `errclassmaint.Declaration()` and the service as the queue handler. Construct
  it with `New(admitter, LogReader, BaselineStore, clock, config)`. Validate the typed
  config before admission. `DefaultConfig()` bounds each pass to 60 pages of 1,000
  entries and each attempt to 10 minutes.
- Supply the scheduled UTC tick from the [shared tick helper](maintd-tick-key.md) at
  `errclassmaint.Period` and call `Service.Admit`. The kind owns the
  `system:error_class_sweep` tenant and its own ordered lane. Read the completed
  checkpoint with `Stored` and report the outcome and read counts once per tick.
- Bind `NewLoggingReader(project, LoggingPost)` to an impersonated reader for
  `LoggingViewer` with `LoggingReadScope`. The transport posts to `LoggingURL` using the
  supplied request deadline and returns the HTTP status and response. Map credential
  setup failure to status 403 and keep response bodies out of logs.
- Bind `NewRedisBaseline(RedisCommand)` to Redis using `redisx.Client.Do` with the
  existing `REDIS_DB_*` bindings. Check the guard and decode flat string arrays from
  `EVAL`. Use bounded calls as in Python and PING on startup for the first execution's
  readback. The adapter uses `errclass:baseline` (9 days) and `errclass:alerted:<fp>` (6 hours).
- Derive gauge changes with `Metrics(lastSuccessfulReceipt, currentReceipt)`. Export
  the existing metric names with one publish per settled tick. On a healthy tick use
  `FinishedAt` for fresh firing timestamps. A failed tick increments the dead-man
  counter by its outcome and preserves the last healthy display gauges.

Redis batches commit before the queue receipt. If the process loses its lease or crashes
in between, the next attempt merges bucket counts by max and honors any alert markers that
committed. A marker from such an attempt can suppress that class before a firing receipt
is recorded.

## Deployment gates

1. Resolve [the shared tick contract](maintd-tick-key.md) and wire the separate job and lane.
2. Obtain David's exact [IAM and network approval](access-maintd-identities.md) and record
   the `INSTALLED:` readback for the approved bindings, egress and first Redis PING.
3. Compare Go and Python fired sets on matching windows for seven days in shadow, with
   independent Redis state seeded from the same baseline and dedupe state. Keep shadow
   metrics isolated from paging. Cutover requires matching fired sets and a quiet dead-man.
