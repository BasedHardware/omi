# Killed listen and batch experiments removed

Four experiments that were already off in production leave the code. Serving behaviour is their off arm.

- `LIVE_PRIVACY_LEASE*` (K-064): the live socket no longer reads a lease document. Production ran `shadow`,
  so this ends the shadow reads. The external write fence is unchanged and was always the authority.
- `stage_queues` (K-065): v3 stages use the one builder queue.
- `manual_end_landing_wake` (K-068): a manual End is retried by the builder's normal schedule.
- `end_checkpoint` (K-069): End no longer sends an audio checkpoint. `X-Omi-Ended-At`, `X-Omi-End-Tapped-At` and
  the audio-custody field `capture_end_checkpoint` stay. An installed app may still send `end_id` on a sync
  upload; the server ignores it and handles the upload as ordinary audio.
- `BATCH_PIPELINE_SHADOW_*` (K-077): no new shadow copies are made. Stored rows marked `shadow` are still
  refused by serving code and still covered by retention and account deletion.

Rollback: revert the commit. No stored format changes.
