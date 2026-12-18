# Regional audio canary and admission reads

Production requests 1% of new WAL reservations and 1% of new raw-live
reservations in us-central1. Release verifies reader coverage before writes.
[Rollback and dual-bucket checks](../../runbooks/sync-ingest-archive.md#step-3-canonical-regional-routing)
preserve existing routes. Historical objects and retention are unchanged.

[Admission](../audio-custody-and-playback.md#pusher-playback-inventory-manifest-reuse)
checks live custody versions, skips redundant per-fragment LISTs and reuses
verified bodies and old Coldline decode facts. The inventory cache retains
its 8 MiB cap with a 900-second production TTL. Compare actual GETs, LISTs,
retrieval bytes, route operations and custody failures before crediting savings.
