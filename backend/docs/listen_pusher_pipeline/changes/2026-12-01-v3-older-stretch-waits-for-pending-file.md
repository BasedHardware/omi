# 2026-12-01: a held older stretch waits for the next file still being transcribed

## What changed

This only runs for owners `config.conversations_v3.settle_older_enabled` admits (#26771's allowlist
`CONVERSATIONS_V3_SETTLE_OLDER_OWNERS`, with `CONVERSATIONS_V3_SETTLE_ON_LANDING` not `off`). For everyone else the
loader makes no extra read and every pass is main's.

When the builder load (`database/conversations_v3.load`) holds a device-sync stretch (`_held_sync_clusters`: a stored
`v3_settle_until`, or old speech that landed less than the lock delay ago), `_hold_for_pending_units` reads that
owner's batch units admitted in the last 30 minutes: one query on the existing `(owner_id, enqueued_at)` index of
`batch_pipeline_{stage}_jobs`, at most 32 documents, 3 s timeout, metadata only (`state`, `capture_at`,
`duration_seconds`, `projection_binding.client_device_id`). A unit that is admitted and has not landed (`ready`,
`retry`, `leased`, `provider_pending`, `provider_running`, `result_ready`, `vendor_held`), from the same device, whose
capture span is less than the silence gap from the held stretch, marks it (`outline.PENDING_UNIT`). A failed or
unreadable lookup marks nothing and is counted as a degraded fallback.

In `outline._settle_older`, a marked stretch whose landing deadline has passed keeps waiting, with no transcribed
audio after it, until `policy.SETTLE_PENDING_UNIT_CAP` (15 minutes) after its first landing. Each hold stores the next
look, `now + policy.SETTLE_PENDING_UNIT_RECHECK` (1 minute, never past the cap), as `v3_settle_until`. So the
existing settlement wake fires at it, `has_pending` sees a future hold and does not chain passes, and
`omi_conversations_v3_settle_older_total` counts the pass. When the pending file lands, its landing marks the
recording pending, which starts a pass, and its landing moves the deadline as any landing does. If the unit
disappears without landing (failed, dead) or the cap passes, the stretch is planned at the next look.

Contract: [Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).

## Why

Production, 2026-12-01, an allowlisted account (times UTC). Newer speech landed at 11:22:15. The phone then uploaded
an older talk as two abutting files:

- F1 (10:40:16 to 10:42:15) landed at 11:25:28 and was held as #26771 intends.
- F2 (10:42:16 to 10:44:15) was uploaded at 11:26:27. Its batch unit waited about 4 minutes for compute admission and
  landed on F1's recording at 11:30:32.

The hold ended at F1's landing plus the lock delay, 11:30:28, 4 s before F2 landed, so the talk became two cards.
A deadline counted only from the last landing loses whenever the next file's transcription takes longer than what is
left of the hold. `test_conversations_v3_settle_pending_unit.py` replays this timeline: two cards on current code,
one with this change.

## Metric

The hold ran, but `omi_conversations_v3_settle_older_total` had no series. Builder tasks run on backend-sync
(`SYNC_TASKS_HANDLER_URL`). The RunMonitoring config deployed on backend-sync (`OMI_GMP_RUN_MONITORING_CONFIG`,
revision `backend-sync-p406613a-24222`) is older than `deploy/cloud_run_gmp_sync.yaml`. Its keep rule lacks this
counter and every v3 family added since the summary-latency change (`summary_wait_total`, `stage_handoffs`,
`end_to_summary`, `speech_gap` and others). The repository config already keeps the counter
(`test_settlement_counter_is_exported_by_sync`). The counter is registered in the process that runs the pass. The fix
is deploy-side: the next backend-sync deploy must re-apply the collector config from the repository.

## Latency and cost

- **A held stretch whose next file is admitted but not landed:** its card waits for that file, at most 15 minutes
  after its first landing instead of 5, and the talk stays one card.
- **Reads:** one jobs query (at most 32 documents) per builder pass that holds a device-sync stretch, for listed
  owners only. **Writes:** the stored deadline once a minute while such a stretch waits.
- **Everything else:** unchanged.
- **Rollback:** empty `CONVERSATIONS_V3_SETTLE_OLDER_OWNERS` or `CONVERSATIONS_V3_SETTLE_ON_LANDING=off`.
