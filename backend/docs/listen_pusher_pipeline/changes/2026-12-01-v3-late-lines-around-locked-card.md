# 2026-12-01: late speech between a finished card's concurrent turns stays one card

## What changed

`planner.preserve_finished_windows` splits a planned window into the lines a protected (finished or held) card keeps
and late runs of unowned lines that become fresh cards. A protected line used to end the open late run whatever
recording it came from. Now:

- A protected line ends the late run only when it is on a recording the run already holds.
- A protected line of another recording is concurrent speech. The run continues past it, and its recording is
  remembered as crossed.
- An unowned line of a crossed recording ends the late run before it. That line is past the protected card on its own
  recording, usually the live continuation, so late speech never stretches across the card into it. This keeps the
  open edge where 3db0387dd1 put it: the open row keeps its own start, and a deletion tombstone inside the card's
  minutes cannot be matched to it (`service._match`) and drop the window.

Windows with `_keep_unmatched_together` are unchanged. No field, query, wake, model call or metric is added, and there
is no switch: it is a planning rule of every live builder, re-derive and backfill pass.

Contract: [Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).

## Why

Production, 2026-12-01, owner account (times UTC):

- An older talk (21:32:15 to 21:36:14) synced from one phone as two abutting files on recording `c41db8db`.
- F1 joined `609cd621`, a finished 21:22 to 21:54 card that another phone recorded live over the same minutes. That
  spent its one late rewrite (`v3_rewrites=1`).
- F2 landed at 22:31:57. Its turns alternate in time with the live card's turns, and each of those turns ended the late
  run, so F2 became 11 cards of 5 to 20 s, one per segment.

It is not specific to that account or to #26927. A metadata-only scan found 270 recordings across 141 users with five
or more cards under 30 s plus a rewritten long card in the 6 h before the p11d13f5 deploy, and 286 across 191 users in
the 6 h after.

## Rollout and rollback

Ships with the backend release. Rollback is a revert of the PR; cards it already planned keep their boundaries.

## Tests

- `tests/unit/test_conversations_v3_engine.py::test_late_sync_speech_between_a_finished_cards_concurrent_lines_stays_one_card`:
  the production shape, 11 cards on main, one card now.
- `tests/unit/test_conversations_v3_engine.py::test_a_finished_cards_line_on_the_same_recording_still_splits_late_speech`.
- `tests/unit/test_conversations_v3_fragmentation.py::test_published_speech_inside_an_open_stretch_leaves_one_open_window`:
  the late turns around a published card are one finished card instead of two, and the open row stays the open edge.
- `tests/unit/test_conversations_v3_fragmentation.py::test_late_speech_of_another_recording_never_joins_the_open_row_across_a_published_card`:
  the open row keeps its start, and an interior tombstone cannot take it.
