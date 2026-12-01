# v3 multipart transcript lifetime and retirement

The v3 builder publishes the live part set with its checked conversation revision. A changed revision queues
superseded parts under the same conversation and refreshes their timestamps if an ID becomes live and retires again.
The builder excludes backfill-tagged cards from multipart publication so grouped undo keeps its original write budget.
The existing account erasure sweep also covers orphaned retirement markers.

Multipart hydration reuses the parent attempt's 30-second time budget on the wired readers, including deferred builder
hydration, MCP detail, and export. MCP performs a final batched authorization and revision check after fetching parts.
A page whose cursor is already stale at the parent stops before reading children. A timed-out reconcile keeps its
pending source and exact claims.

The writer and reclamation both default off. Writes also require an explicit eligible owner cohort.
Reclamation requires an explicit enablement, a ready
collection-group due index, and a Release decision after bounded-reader deployment and drain. Disabling the writer
stops both new seals and reclamation while existing referenced parts remain readable.

One successful supersession adds one marker read and write. The sweep takes at most eight due markers per run, each
with one three-document transaction attempt and up to 32 deletes. The final MCP batch adds at most two document reads
to a successfully hydrated multipart detail. The pilot must report aggregate reads including retries, writes, latency,
timeouts, and retirement backlog using existing probes.

This change concerns the v3 projection and read boundary in the [pipeline contract](../../listen_pusher_pipeline.mdx).
The loopback Firestore suite exercises real builder and MCP entry points, ownership races, blocked undo eligibility,
direct part replacement, and bounded sweep behavior.
