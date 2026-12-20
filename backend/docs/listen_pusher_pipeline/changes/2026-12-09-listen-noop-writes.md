# Live transcript timestamps and reconnect renewals

The live segment transaction persists `finished_at` and the configured lifecycle clocks.
After that commit, the legacy listen path refreshes the search index at its existing
post-content hook. Photo-only flushes still use the standalone timestamp writer.

Reconnect renewals check both existing transaction snapshots against the requested
lease and update only the documents whose timestamps differ. Producer fencing and
the lease duration still apply.

These changes use the existing rollout configuration. For release verification,
compare the no-op update rates for the two write callers on the serving revision
and check live transcript freshness and lease renewal. See the
[lifecycle clocks and reconnection contract](../../listen_pusher_pipeline.mdx).
