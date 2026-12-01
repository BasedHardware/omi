# V3 shows a pendant safety copy's repeat of live speech once

When a live session drops mid-conversation, the pendant's safety copy of the same audio syncs in later and
is transcribed a second time with different line breaks. Its lines straddle, cut short or extend the live
lines that already hold the same words. For an owner outside the sync lineage allowlist, intake keeps nearly
all of it:

- whole-batch targeting (`utils/sync/recording_session_target.py`) binds the copy to the live row or not;
- the fleet energy trim cuts audio only on strong proof, with a 1 s margin;
- merge text dedupe (`utils/sync/merge_dedupe.py`) needs an identical tokenisation of eight or more tokens;
- lineage dedupe (`utils/sync/live_speech_dedupe.py`) needs capture proof and a live window covering every word.

The v3 projection (`outline.stretches`) then dropped another recording's line only when it was 0.92 similar as
a whole and started within 20 s, and never a line of the same recording, so a bound copy always showed. The
conversation showed the same 30 s twice, interleaved.

## Change

`CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE` (default `on`, ops kill switch), `utils/conversations/v3/sync_repeats.py`,
called from `outline.stretches` (every builder, backfill and re-derive pass):

- Each `sync:`-scoped line is compared with the projection's other lines (any scope but `sync:` and
  `legacy-conversation:`) by three-word phrases (a contraction is one word), in recorded time: a phrase counts
  only against the same phrase at most 10 s away (word times spread evenly over each line's span).
- A repeat is a run of six or more of the line's words that continues word by word through the other lines
  (running on from the end of one line into the start of the next). Phrases from two unrelated sentences never
  join into one. Consecutive lines of one sync recording (pauses of at most 3 s) are read as one stream, so a copy
  that splits a sentence into short lines still repeats it. New words are kept when they make a run of three or
  more words in that stream, across line breaks too (speech only the copy heard); a cut-off word or two goes with
  the repeat.
- Every covering phrase is indexed by phrase and instant, so each lookup reads only its own 10 s of recorded time
  (a two-hour copy beside two hours of live: 0.03 s CPU).
- Each phrase occurrence of another line accounts for one repeat, nearest first and in time order. Sync lines
  the projection already hides (an exact duplicate, a deleted span) spend every phrase they match, however short.
  So a sentence said again after the live stream dropped stays.
- Only lines the existing duplicate rule kept can cover: when that rule keeps a sync line and drops live's twin,
  the sync line is not hidden as well. A live line the user deleted still covers its copy.

Only what the conversation shows changes. A hidden line stays in the projection, marked
(`sync_repeats.HIDDEN`), and a trimmed line keeps its segment id and recorded span with shorter text. Grouping,
ownership (`planner.Ownership`, `preserve_finished_windows`), audio claims and playback pieces therefore see
exactly the lines they saw before, so a conversation whose only audio is the pendant copy keeps its playback.
`planner.build` leaves hidden lines out of the transcript (a new window of nothing but hidden lines keeps them),
`planner.word_count` does not count them, and refinement compares only shown lines.

Stored recording segments are never changed. An open conversation is rebuilt on each pass, so it shows the change
at once. A finished conversation only gains lines (`planner.build`): one that already shows a copy keeps it, and
for a `sync:` line whose id it already holds it keeps the stored variant, whole or trimmed. Off shows hidden lines
again on the next projection, in the same conversation (they are still inside its claims); a line a finished
conversation stored trimmed stays trimmed.

## Risk

- Speech said again within 10 s, while only the copy heard the repeat, loses the six or more words live already
  holds when the copy did not also hold the original (it started mid-sentence:
  `test_known_limit_a_repeat_inside_the_window_loses_the_words_the_copy_missed`). Another person repeating a
  six-word run in those seconds is the same case; speaker labels cannot tell them apart, because live and sync are
  diarized separately. When the copy holds both utterances, each live phrase hides only one of them.
- A clock offset of more than about 10 s between the two captures leaves the copy shown, as before.
- Unspaced scripts (Chinese, Japanese, Thai) have no word breaks, so no phrases match and nothing is hidden.

## Evidence

- Pipeline lab scenario `sync_safety_copy_repeats_live` (live lane, sync fragment of the same audio): `origin/main`
  shows 21 lines and 258 words, this change 18 lines and 202 words; the kill switch off matches `origin/main`.
- `tests/unit/test_sync_live_repeat_lines.py`: the safety WAL bound into the live row through
  `assign_in_transaction` (the shape the lab cannot produce) and the unbound copy row, synthetic text with the
  incident's line breaks.
- `tests/unit/test_conversations_v3_sync_repeats.py`: full, partial and no cover, genuine repeats, two people
  with the same opening words, phrases from unrelated sentences, short duplicates spending their words, the window
  boundary, the kill switch, and a finished conversation routed through `preserve_finished_windows` and rebuilt
  across a flip of the switch.
