# 2026-12-01: a held older stretch waits for the next file still being transcribed

## What changed

This only runs for owners `config.conversations_v3.settle_older_enabled` admits (#26771's allowlist
`CONVERSATIONS_V3_SETTLE_OLDER_OWNERS`, with `CONVERSATIONS_V3_SETTLE_ON_LANDING` not `off`). For everyone else the
loader makes no extra read and every pass is main's.

When the builder load (`database/conversations_v3.load`) holds a device-sync stretch (`_held_sync_clusters`: a stored
`v3_settle_until`, or old speech that landed less than the lock delay ago), `_hold_for_pending_units` reads that
owner's batch units whose capture starts within about 40 minutes before to 5 minutes after the stretch. It is one query
of `batch_pipeline_{stage}_jobs` per held stretch on the existing `(state, owner_key, capture_at, segment_id)` index,
filtered by state, owner and that capture window before its limit, and it reads metadata only. Each query asks for at
most 16 documents within 3 s. Its whole limit is charged before it is sent against the pass's `SiblingReads`
allowance (32 documents, 10 s), which the held-sibling lookup and every load retry of the pass share.

A unit marks the stretch (`outline.PENDING_UNIT`) when all of these hold:

- its speech is not on a recording yet: admitted and not transcribed (`ready`, `retry`, `leased`, `provider_pending`,
  `provider_running`, `result_ready`, `vendor_held`), or `committed` while projection has not acknowledged it
  (`delivered_at` unset, and no recovery settled it away);
- it is capture-compatible with the held recordings (`utils.sync.live_overlap.compatible_capture`'s rules on its
  metadata): same source, same known device, same lock state, and neither side on a receipt or estimated clock;
- its capture span is less than the silence gap from the stretch.

A failed lookup marks nothing, ends lookups for the pass and is counted as a degraded fallback. The census selector
guard carries a reviewed exception for this page (`config/batch_census_selectors.py`).

In `outline._settle_older` every hold also stores the stretch's wait cap, `v3_settle_cap_at`: its first landing plus
`policy.SETTLE_PENDING_UNIT_CAP` (15 minutes). It is fixed at the first hold and kept until the stretch is planned, so
a file appended to the same recording, which moves that recording's landing clock, cannot extend it. A marked stretch
whose landing deadline has passed, with no transcribed audio after it, keeps waiting until the cap. Each such hold
stores its next look, `now + policy.SETTLE_PENDING_UNIT_RECHECK` (1 minute, never past the cap), as `v3_settle_until`,
and the same instant as `v3_settle_recheck_at`. The next look gets the existing settlement wake. `has_pending` sees a
future hold and chains no passes. `omi_conversations_v3_settle_older_total` counts the pass.

A stored look is never the stretch's deadline. When a pass no longer finds the unit, because it landed, failed or the
lookup did not run, the landing deadline (latest landing of its own sources plus the lock delay) decides, and so does
the off-page sibling wait, which counts from that deadline. A planned stretch clears all three fields.

Contract: [Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).

## Why

Production, 2026-12-01, an allowlisted account (times UTC). Newer speech landed at 11:22:15. The phone then uploaded
an older talk as two abutting files:

- F1 (10:40:16 to 10:42:15) landed at 11:25:28 and was held as #26771 intends.
- F2 (10:42:16 to 10:44:15) was uploaded at 11:26:27. Its batch unit waited about 4 minutes for compute admission,
  was committed at 11:30:30.737, and its speech was assigned to F1's recording at 11:30:32.262.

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
- **Reads:** for listed owners only, one jobs query per held stretch per builder pass, at most 32 documents per pass
  across all its load attempts. A capture window usually holds 1 to 3 units. The worst case at full rollout is about
  1.5M reads a day (`.github/firestore-collection-budgets.json`). **Writes:** the stored look once a minute while such
  a stretch waits, and the cap once per stretch, in the recording update the hold already writes.
- **Everything else:** unchanged.
- **Rollback:** empty `CONVERSATIONS_V3_SETTLE_OLDER_OWNERS` or `CONVERSATIONS_V3_SETTLE_ON_LANDING=off`.
