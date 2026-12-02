# 2026-12-01: a held older sync stretch waits 10 minutes after its latest landing

## What changed

For owners `settle_older_enabled` admits (`CONVERSATIONS_V3_SETTLE_OLDER_OWNERS`), an older device-sync stretch held
while its speech settles (`outline._settle_older`, #26771) now waits `policy.settle_older_wait(lock_delay)` after the
latest landing of its own sources: `policy.SETTLE_OLDER_SYNC_WINDOW` (10 minutes), never less than the lock delay. It
waited the lock delay (5 minutes). The loader's seed check for the off-page sibling lookup
(`conversations_v3._held_sync_clusters`) uses the same wait.

Nothing else moves. Which stretches are eligible, the stored `v3_settle_until` deadline, the settlement wake, the
sibling wait and the retry are #26771's. A held stretch is left out whole and planned whole, so the change cannot cut
a recording: it only moves when the hold ends. No field, query, wake, metric or switch is added.

Contract: [Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).

## Why

Production, 2026-12-01, owner account (times UTC): an older talk synced as two abutting files. F1 landed 11:25:28. F2
waited about 4 minutes for batch transcription and landed on F1's recording at 11:30:32, 5 min 4 s after F1. The hold
ended at F1's landing plus the lock delay, 4 s before F2, and the talk became two cards.

#26927 shipped a 10-minute window with a 20-minute cap and was reverted (#26959) after a check on the owner account
produced 11 cards of about 10 s. The window did not cut them:

- The two files landed on a recording whose minutes another phone had recorded live. That stretch has two devices, so
  `_settle_older` never held it.
- The live card over those minutes had already spent its one late rewrite, so it took no more late speech. F2's
  turns alternated with that card's turns, and `planner.preserve_finished_windows` closed the late run at each of
  them: one card per turn.
- The same replay gives 11 cards on #26927's parent and on #26927, and one card since #26965
  ([late lines note](./2026-12-01-v3-late-lines-around-locked-card.md)).

This change is #26927 without the cap and its helpers: the wait restarts only on a landing of the stretch's own
sources, as #26771's lock-delay wait already does.

## Trade-off

For listed owners an older synced talk's card can appear up to 10 minutes after its last file lands (5 before). A next
file landing more than 10 minutes after the previous one still becomes a second card.

## Fail-open

A clock the wait cannot place (`outline.shifted` returns None) keeps main's plan for that stretch, as before. Owners
off the allowlist and `CONVERSATIONS_V3_SETTLE_ON_LANDING=off` never reach the wait. No new fallback path is added, so
no new fallback event: the loader's existing `v3_settle_siblings` degraded event is unchanged.

## Rollout and rollback

Ships with the backend release, for allowlisted owners only. Rollback is a revert of the PR, or
`CONVERSATIONS_V3_SETTLE_ON_LANDING=off` / an empty allowlist for the whole hold.

## Tests

- `tests/unit/test_conversations_v3_settle_sync_window.py`: the 5 min 4 s file (two cards with the lock-delay wait, one
  with the window), a file after the window (two cards), a landing that restarts the window, the loader seed, owners
  off the allowlist (main's plan), and the concurrent finished card (11 cards on #26927, one late card now).
- `tests/unit/test_conversations_v3_settle_older.py` replays #26771's hold mechanics with the window pinned to the lock
  delay.
- Pipeline lab: `sync_second_file_five_minutes_later` (one card; fails on main before this change),
  `sync_second_file_five_minutes_later_unlisted` (main's two cards), `late_sync_inside_concurrent_finished_card`
  (12 holders on #26927's code, 2 now), and `sync_files_after_newer_speech` (combined card at 6061 s). Sync fragments
  in a scenario may now give `appends_to`, so a later file lands on an earlier file's recording.
