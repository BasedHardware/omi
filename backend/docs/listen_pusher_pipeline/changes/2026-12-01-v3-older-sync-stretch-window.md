# 2026-12-01: a held older sync stretch waits a 10-minute window after its latest landing

## What changed

This only runs for owners `config.conversations_v3.settle_older_enabled` admits (#26771's allowlist
`CONVERSATIONS_V3_SETTLE_OLDER_OWNERS`, with `CONVERSATIONS_V3_SETTLE_ON_LANDING` not `off`). For everyone else every
pass is main's: no new reads, writes, wakes or metrics.

`outline._settle_older` used to hold an older, unplaced device-sync stretch until the lock delay (5 minutes) after the
latest landing of its own sources. It now holds it until `policy.SETTLE_OLDER_SYNC_WINDOW` (10 minutes) after that
landing, capped at `policy.SETTLE_OLDER_SYNC_CAP` (20 minutes) after the stretch's first arrival.

- The first arrival is the earliest of its sources' `arrival_at`, which sync keeps when a file appends to a recording,
  and their landings.
- A file that lands inside the window joins the stretch and restarts the window.
- The cap means files that keep landing can never hold it forever.

The cap (`outline.settle_older_cap`) is recomputed every pass from all the sources of the stretch as it is grouped
now, and it bounds every wait of the stretch:

- the window;
- a deadline a source stored before it joined this stretch;
- the off-page sibling wait (the deadline plus `TRANSCRIPT_WAIT`).

A retry for a hold past its deadline, and its 30 s rotation in `preview_wakes`, are never scheduled after the cap. The
cap is kept in memory only and never stored.

`outline.settle_older_deadline` computes the deadline. The loader (`_held_sync_clusters`, which seeds the off-page
sibling lookup) and the plan both use it. The deadline is stored as `v3_settle_until`, and the existing settlement wake
fires at it, as in #26771. No field, query, wake or metric is added.

Contract: [Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).

## Why

Production, 2026-12-01, an allowlisted account (times UTC). Newer speech landed at 11:22:15. The phone then uploaded
an older talk as two abutting files:

- F1 (10:40:16 to 10:42:15) landed at 11:25:28 and was held.
- F2 (10:42:16 to 10:44:15) waited about 4 minutes for batch transcription and landed on F1's recording at 11:30:32,
  5 min 4 s after F1.

The hold ended at F1's landing plus the lock delay, 11:30:28, 4 s before F2 landed, so the talk became two cards. A
first attempt waited on the batch job of the next file. Review found races between the recording read, the job read
and the plan, and a read cost that was hard to bound. A fixed window needs no reads and covers transcription that
takes up to 10 minutes. `test_conversations_v3_settle_sync_window.py` replays this timeline: two cards with the
lock-delay wait, one card with the window.

## Latency and cost

- **An older synced talk held behind newer speech from the same device:** its card appears up to 10 minutes after
  its last file lands, instead of 5, and never more than 20 minutes after its first file arrived. Listed owners only.
- **Limit:** a next file that lands more than 10 minutes after the previous one, or after the cap, still starts a
  card of its own.
- **Reads, writes and wakes:** unchanged. One stored deadline and one settlement wake per hold, as in #26771.
- **The pipeline lab scenario** `sync_files_after_newer_speech` now expects the combined card at F2's landing plus
  10 minutes (6061 s).
- **Rollback:** empty `CONVERSATIONS_V3_SETTLE_OLDER_OWNERS` or `CONVERSATIONS_V3_SETTLE_ON_LANDING=off`.

## Metric

`omi_conversations_v3_settle_older_total` had no series although the hold ran. Builder tasks run on backend-sync
(`SYNC_TASKS_HANDLER_URL`). The RunMonitoring config deployed there (`OMI_GMP_RUN_MONITORING_CONFIG`, revision
`backend-sync-p406613a-24222` on Dec 1) is older than `deploy/cloud_run_gmp_sync.yaml`. Its keep rule lacks this
counter and other v3 families added since #26708. The repository config already keeps it, so the next backend-sync
deploy must re-apply the collector config from the repository.
