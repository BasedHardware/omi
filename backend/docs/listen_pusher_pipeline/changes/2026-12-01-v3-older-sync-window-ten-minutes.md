# 2026-12-01: a held older sync stretch waits 10 minutes after its latest landing

## What changed

For owners `settle_older_enabled` admits (`CONVERSATIONS_V3_SETTLE_OLDER_OWNERS`), an older device-sync stretch held
while its speech settles (`outline._settle_older`, #26771) now waits `policy.settle_older_wait(lock_delay)` after the
latest valid landing of its own sources: `policy.SETTLE_OLDER_SYNC_WINDOW` (10 minutes), never less than the lock
delay. It waited the lock delay (5 minutes).

- **Which landings get the window.** Only a landing at least the lock delay after the stretch's speech ended (old
  speech that landed late: a synced backlog). A stretch that landed while its speech was fresher, or that has no
  readable landing stamp, waits the lock delay, as on main. `outline.settle_older_due` is that one rule; the plan and
  the loader's seed check for the off-page sibling lookup (`conversations_v3._held_sync_clusters`) both call it.
- **Sliding, no cap.** Every landing of the stretch's own sources inside the wait restarts it, as #26771's wait did.
  The deadline is the latest of the stored `v3_settle_until` deadlines and that landing deadline. A held stretch with
  a pending same-device sibling off the loaded page still waits for it up to `policy.TRANSCRIPT_WAIT` (15 minutes)
  past its deadline. So a stretch can stay pending more than 20 minutes after its first landing.
- **One pre-read clock.** `service.reconcile` takes the settlement clock before it reads the pass's recordings and
  passes it to the bounded and the plain loader (`settle_now`) and to `outline.stretches`. A file that lands while the
  pass runs moved the deadline after the pass read the stretch; a clock taken at planning time released the stretch
  it had read without that file. Every other clock of the pass is unchanged, and the commit's moved-speech retry
  still runs.
- **Read cost.** No query shape is added. On a full pending page the sibling query (16 documents a query) is issued
  for a late-landed file through the 10-minute wait instead of the 5-minute one, so it can run in more passes: one
  more query at a one-seed page and at a 32-row page in the full-page test. An owner off the allowlist issues exactly
  the queries it did before.
- **The wider lookup has a scope of its own.** Main's sibling lookups run where they did, before the closure, on the
  pass's 32-document and 10-second allowance and its failure flag, and nothing else touches those: every bounded
  load attempt (32, 8, 1 rows) and a batch-cap retry find them as main leaves them. The lookup for a file only the
  window still holds runs once the page has passed its closure checks, on `SiblingReads.widened`: at most 16
  documents and 3 seconds a pass, its own failure flag, and never more documents than main's allowance has left, so a
  pass's load ladder still reads at most 32 documents in all. Only a pass that re-enters after a commit-time batch
  cap can read more (main's remainder again, so at most 48), because main's lookups keep their whole remainder
  there. The time that lookup takes is given back to main's 10 seconds (13 seconds a pass in all).
- **The wider lookup defers only a late stretch.** The loader judges each file by its own capture end; the plan
  judges the whole stretch. A file that only the window makes a seed (no stored wait, past the lock delay after its
  landing) is looked up in clusters of its own, and its marker (`outline.SIBLING_BY_WINDOW`)
  defers the stretch only when the whole stretch is late. A stretch too fresh for the window is planned as on main,
  and main's own deferrals (a stored wait, a landing under the lock delay ago) are unchanged.

Which stretches are eligible, the stored `v3_settle_until` deadline, the settlement wake and the retry are #26771's.
A held stretch is left out whole and planned whole, so the change cannot cut a recording: it only moves when the hold
ends. No field, query, wake, metric or switch is added.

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

For listed owners an older synced talk's card can appear up to 10 minutes after its last file lands (5 before), and
later still while a pending sibling of it sits off the loaded page (above). A next file landing more than 10 minutes
after the previous one still becomes a second card.

## Fail-open

A clock the wait cannot place (`outline.shifted` returns None) keeps main's plan for that stretch, as before. Owners
off the allowlist and `CONVERSATIONS_V3_SETTLE_ON_LANDING=off` never reach the wait.

One fallback is new. A stored `v3_speech_landed_at` that is not a valid instant cannot start the window: the stretch
waits the lock delay from its speech, as on main, and the pass logs `event=v3_settle_older outcome=landing_unreadable`
and calls `record_fallback(component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded')`
(`.github/agent-docs/fallback-telemetry.md`). A legacy recording without the field takes the same plan silently: that
is the ordinary path. The loader's existing `v3_settle_siblings outcome=unread` degraded event is unchanged for main's
lookups. The window lookup adds one: when it fails, or its allowance (reads or seconds) ends before it has an answer,
the file keeps main's plan, the pass logs `event=v3_settle_siblings outcome=window_unread` and calls
`record_fallback(component='other', from_mode='load', to_mode='none', reason='other', outcome='degraded')` once, and
no later attempt of the pass repeats that lookup. A pass whose main lookup failed runs no window lookup.

## Rollout and rollback

Ships with the backend release, for allowlisted owners only. Rollback is a revert of the PR, or
`CONVERSATIONS_V3_SETTLE_ON_LANDING=off` / an empty allowlist for the whole hold.

## Tests

- `tests/unit/test_conversations_v3_settle_sync_window.py`: the 5 min 4 s file (two cards with the lock-delay wait, one
  with the window), a file after the window (two cards), a landing that restarts the window, a file landing during a
  pass that plans after the deadline (no stale card, one card at the moved deadline), the pre-read clock reaching both
  loaders, missing and unreadable landing stamps (main's plan, the fallback counted, a stored wait kept), landings on
  both sides of the late-landing rule in the plan and the loader, a full pending page at 1 and 32 rows for a listed
  and an unlisted owner (query sequence), a full page whose stretch is too fresh for the window with a sibling past
  the page (published at once, as on main; a stored wait still defers), the load ladder after a closure overflow
  (a window seed on the 32- and 8-row pages, with or without a failing window query: main's allowance stays 30 / 28 /
  12, the 1-row load finds F1 and the hold is kept, where 1a3384cb27 published an F2-only card), a window lookup that
  fails or runs out (main's reads, flag and seconds as without it on the next attempt, one fallback counted), owners
  off the allowlist (main's plan), and the concurrent finished card (11 cards on #26927, one late card now).
- `tests/unit/test_conversations_v3_settle_older.py` replays #26771's hold mechanics with the window pinned to the lock
  delay.
- Pipeline lab: `sync_second_file_five_minutes_later` (F2 lands on F1's recording 304 s later, as in production: one
  60-line card on Home), `sync_second_file_five_minutes_later_unlisted` (the same timeline off the allowlist: main's
  two cards),
  `late_sync_inside_concurrent_finished_card` (12 holders on #26927's code, 2 now), and `sync_files_after_newer_speech`
  (combined card at 6061 s). Sync fragments in a scenario may give `appends_to`, so a later file lands on an earlier
  file's recording: every file appended so far stays on it, and the target must arrive first
  (`tests/unit/test_pipeline_lab_scenario.py`).
