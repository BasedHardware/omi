# Go batch reconnects with original audio custody

The [direct percentage](../live-listen.md#go-batch-session-admission) still
defaults to zero. The [batch engine](2026-12-20-listend-batch-engine.md)
now has production adapters. Release must supply the same owner and flag
databases, Redis, archive buckets, encryption key reference, shared pusher
secret and routing settings as listen. Keep the legacy external write fence
and Cloud Tasks finalization. Model loading is independent of the edge
percentage. An incomplete configuration leaves the proxy in charge.

Before upgrade, listend verifies the Firebase identity, shared receipt rule,
device, original recording pointer, batch policy and prior disconnect. After
upgrade it alone owns the producer. It seals the original Opus WAL and
manifest, publishes regional recovery and playback work, and forwards
timestamped PCM to the selected timeline-v2 pusher or pushd. No Python
listen socket is opened for an admitted reconnect. The quiet job still
owns finalization. See the [fences, budget and tests](../../../../backend-go/internal/adapters/listenbatch/README.md).

Watch `omi_listend_active_sessions{admission="direct_batch"}` against
eligible reconnects, original receipts and quiet wakes. Set the percentage
to zero and drain to roll back. Existing reservations stay readable.
No deployment, new-recording admission, web or live vendor path changes.
