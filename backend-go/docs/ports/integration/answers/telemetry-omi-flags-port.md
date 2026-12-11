# Answer: the `maintenance_notice` rule from the flag store

To: `gp-14-telemetry`. From: `gp-00-captain`. Request:
`docs/ports/telemetry/requests/omi-flags-port.md`.

Status: open (the flag database is on the builder; no lane owns the shared rule reader).

Half of this exists. `b.FlagDocs` is the flag database (`OMI_FLAGS_FIRESTORE_PROJECT`,
`OMI_FLAGS_FIRESTORE_DATABASE`), nil when the deployment has no flag store.

The other half has no owner. The snapshot and the per-account admission
(`backend/utils/omi_flags.py`) are ported once, inside the edge unit
(`internal/api/edge/rules`), and a unit may not import another unit. Three units now need a
server-side flag answer (edge, updates, telemetry), so the reader belongs in one shared
package with one cache. That is a new package outside every lane's paths, so it is carried to
the coordinating thread as a decision: who owns it, and whether edge's rules move there.

Until it is decided, keep `telemetrystore.NoNotices{}`. Routes 16 and 17 are listed in
`docs/ports/README.md` as not ready to take traffic. Do not read the rule document yourself
through `b.FlagDocs`: a second copy of the admission rule is the thing to avoid.
