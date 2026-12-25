# A playback list never takes the transcript's room (2026-12-24, SCA-10869)

A conversation's playback list (`audio_files`) and its transcript share one Firestore record, which can't pass 1 MiB.
Pieces share an entry of about 400 bytes only when they meet within 1 ms. A phone stamps each piece on its own clock,
so a long recording could hold about a thousand entries. One filled its record, and its new text could not be written.

- **Long lists are joined.** When the exact grouping gives more than 50 entries, neighbours up to 1 s apart or
  overlapping by up to 1 s share one, up to 2 hours long (`join_near_groups`). Every piece keeps its own span, so times stay true: the
  builders fill a gap with silence and play an overlap once. Shorter lists don't change.
- **Lists are limited.** `apply_projection`, used by batch saves and list repair, refuses a list that grows past
  128 KiB or takes its record past 900 KiB. The row keeps the list it has, and the rest of the audio stays stored but
  unlisted. A list that shrinks is always written.

**Not covered.** Pusher, merges and legacy sync write their lists through `update_conversation`. They get the joining
but not the limit.

**Rollout.** No flag, migration or backfill. An existing list changes only the next time it is rebuilt.

**Metric.** `omi_sync_playback_audio_files_total{outcome="too_large"}`, with a log line. List repair
reports the same outcome in its `dispositions`.
