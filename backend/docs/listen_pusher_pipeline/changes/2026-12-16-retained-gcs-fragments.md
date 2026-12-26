# Reuse verified bytes during retained audio discovery

SCA-6215 separates admission and partial inventory GETs on the storage
executor and attributes retained reads to the consuming walk. Compact
standard custody manifests fit more versions within the existing limit.
Repeated Coldline fragments can share the same pinned payload within one
walk. Each still checks frame evidence, decode and sample coverage.

Both changes default on. See the [controls and memory bounds](../audio-custody-and-playback.md#pusher-playback-inventory-manifest-reuse)
and [rollout readback](../../runbooks/private-sync-inventory-manifest-reuse.md#sca-6215-listed-reads).
