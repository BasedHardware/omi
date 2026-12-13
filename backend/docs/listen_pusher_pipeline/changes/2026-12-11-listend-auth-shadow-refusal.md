# Listend shadow auth on refused upgrades

The relay compares auth verdicts for `/v4/listen` upgrades when Python explicitly marks a credential rejection. Unmarked refusals, including certificate fetch failures, do not count as token denials. The shadow verdict never controls admission.

See the [upgrade wire contract](../../listen_pusher_pipeline.mdx#6-event-wire-protocol). Dark production stays limited to the internal/test allowlist at 0% external traffic.
