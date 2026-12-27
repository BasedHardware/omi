# Keeping deleted speech out of rebuilt conversations

The builder, legacy conversion and both re-derive loaders check
[deletion markers](../../../database/conversations_v3_deleted_time.py) before planning outlines. A marker
left by a merge redirect is ignored. A merge the owner later deleted still protects its recorded interval.
A silent Finish does not mark other recordings as speech.

- A surviving card keeps the lines it already claims. An explicit recording cut or a claim naming the
  deleted card identifies its own interval. A copy on another recording needs a whole line from an
  explicit cut on a loaded recording, identical words after case and whitespace normalization, at least
  eight distinct words, and both endpoints within ten seconds. This comparison happens in memory.
- Clock overlap alone, including speech in a pause, leaves the line undecided. The same applies to a
  short line just outside the interval within the two clocks' ten-second allowance. An older marker
  without an end uses the recording's own cut or claim when available. Otherwise the uncertain interval
  runs no later than deletion, up to twelve hours after the start.
- Uncertain lines stay on the source. The plan excludes them from text, audio claims and playback and
  does not invent a silent Finish. Other speech can still form cards. The source keeps its audio,
  `v3_pending` and a `v3_deletion_wait_until` retry time. The wait moves behind ready work in pending
  order and the stale-pending sweep retries it after a day. An earlier pass can reconsider it. Time
  passing never settles a line. A new cut, corroborating evidence, corrected bounds or removal of an
  erroneous marker can resolve a wait.
- A manual rebuild with an undecided line blocks that partition before model calls or donor changes.
  It does not park the live builder. Other target and source checks remain in force.

The marker read uses the automatic `created_at` index, one range per group of nearby lines. The save
checks those ranges again inside its transaction so a deletion under a different ID cannot slip through.
A pass without words or with every source fully claimed by a loaded live card needs no range read.
No words, identifying examples or hashes are copied to markers or metrics.

`omi_conversations_v3_set_aside_total{reason="deleted_time",outcome="waiting"}` counts recordings entering
a wait. `omi_conversations_v3_deleted_time_lines_total{place="waiting"}` counts their undecided lines.
Retries in the same wait do not increment either count. The `inside` and `beside` series count confirmed
lines in finished recordings leaving the queue.

This draft changes no rollout setting. Older builders ignore the wait field and can re-publish speech
when a recording is revisited. Keep waiting recordings out of older builders during rollback.
