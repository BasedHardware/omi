# 2026-11-30: the 120 s notes wait reaches backend-listen and pusher

## What changed

`SYNC_PROCESSING_QUIET_SECONDS=120` is added to the prod shared ConfigMap (`prod-omi-backend-config`), which
`backend-listen` and `pusher` load with `envFrom`. No code or chart change. Contract:
[Sync full-processing settle window](../../listen_pusher_pipeline.mdx#sync-full-processing-settle-window-occasion-architecture-step-1).
It follows [2026-11-29-sync-notes-quiet-120.md](./2026-11-29-sync-notes-quiet-120.md), which set the value on the
Cloud Run services.

## Why

The enroller computes the outbox due time, not the service that later admits the row. `backend-listen` ingests
already-transcribed late audio (`utils.sync.late_audio.ingest_late_transcript`) and marks the outbox with
`sync_hold`, so `due_at = now + quiet_seconds()` is evaluated there, with the 600 s default. Prod, 2026-11-30
03:18 to 05:18 UTC, 304 held conversations: 35 (11.5%) were claimed once, 624 to 811 s after their last audio,
with summary lane `live` and `sync_hold` set, while every Cloud Run service already served 120.

## Rollout and rollback

The ConfigMap is written by the listen Helm deploy and the full backend deploy; pods read it at start, so the
value serves after the next `backend-listen` rollout. Verify with
`kubectl -n prod-omi-backend get configmap prod-omi-backend-config -o jsonpath='{.data.SYNC_PROCESSING_QUIET_SECONDS}'`
and, after the rollout, outbox rows with `summary_lane=live` and `sync_hold=true` claimed about 120 s after the
last content arrival. Rollback: remove the entry (default 600).
