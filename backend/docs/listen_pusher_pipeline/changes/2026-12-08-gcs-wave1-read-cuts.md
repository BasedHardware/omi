# Reuse GCS playback discovery and verified metadata

SCA-4225 Wave 1 reuses completed encoded-chunk listings within one build
and uses a verified primary source inventory to skip the initial derived
lookup for stamped playback. Fresh publication checks still cover both
buckets. Private-sync playback and batch staging recovery reuse
operation-local metadata with conditional media reads. The read paths
preserve paid raw audio custody and authorized access checks.

See the [Wave 1 runtime switches and readback counters](../../runbooks/private-sync-inventory-manifest-reuse.md#sca-4225-wave-1).
