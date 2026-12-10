# 2026-12-09 — Batch-arrival realtime webhooks; unenrolled owners keep personal extraction

## 1. Realtime webhooks and apps for batch-projected speech (SCA-3363)

Under local preview and server-batch-only capture no cloud live STT stream runs, so the owner's
developer `realtime_transcript` webhook and enabled realtime (`transcript_processed`) apps received
nothing for that speech.

- `Projector.assign_parts()` calls `utils.batch_pipeline.realtime_webhooks.dispatch_batch_realtime_webhooks`
  after `assign_sync_conversation` commits a part, with that assignment's survivors (the part's newly
  committed segments, after dedupe against existing rows). A `ProjectionReplay` never reaches the call.
- Same sinks and payload shape as the live path (`routers/pusher.py::_dispatch_transcript_item`):
  `realtime_transcript_webhook` and `trigger_realtime_integrations`, segments via `transcript_segment_for_client`.
- Cost: no extra STT. Owners with no consumer pay two Redis reads (webhook toggle, enabled-app set).
  Consumers add one Redis `SET NX` claim, `batch_rt_webhook:<segment_id>:<part_index>` (TTL 1 day,
  `database/batch_realtime_webhook_claims.py`), so delivery is at most once per part.
- Delivery runs on one lazily started daemon event loop capped at 64 parts in flight; a full cap drops
  the part (`dropped_full`). A slow partner endpoint never holds a projection worker.
- Skips: kill switch `BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED` (default on, read through
  `config.policy.kill_switch`); locked binding or row; redrives; captures that ended more than two
  hours ago (fixed `MAX_AGE_SECONDS`); record-origin parts without the `server_batch_only` marker (top level or
  `external_data`, as `config.server_batch.owned` reads it), because a live stream already delivered them.
- Metric: `omi_batch_realtime_webhook_dispatch_total{outcome}`.
- Contract: [Mobile local-preview lane](../../listen_pusher_pipeline.mdx#mobile-local-preview-lane-kill-switch-default-on).

## 2. Unenrolled owners keep memories, action items and short tasks (ruling: R-20261026-02)

`utils.conversations.admission.owner_absence_conclusive()` treated a segment with no
`speaker_identity_status` and `is_user=False` as proof the owner was absent. That is the default
shape for owners with no voice profile and for legacy segments, so their personal extraction was
blocked. Only explicit non-owner evidence decides now: `not_user`, or `no_match` with a resolved
`owner_profile_compared=True` receipt.
