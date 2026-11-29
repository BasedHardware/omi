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
- A run of six or more words the other lines already hold is a repeat and is hidden. What is left is kept when
  it is a run of three or more words (speech only the copy heard), with the line's span cut in proportion; a cut-off
  word or two at a line break is dropped with the repeat.
- Each phrase occurrence of another line accounts for one repeat, nearest first and in time order. Sync lines
  the projection already hides (an exact duplicate, a deleted span) spend their phrases too. So a sentence said
  again after the live stream dropped stays.
- Only lines the existing duplicate rule kept can cover: when that rule keeps a sync line and drops live's twin,
  the sync line is not hidden as well. A live line the user deleted still covers its copy.

Stored recording segments are never changed. An open conversation is rebuilt from the projection on each pass,
so it shows the change at once. A finished conversation only gains lines (`planner.build`): it keeps every line
it already stored, so one that already shows a copy keeps it. For a `sync:` line whose id it already holds it
keeps the stored variant, whole or trimmed, so neither this change nor flipping the kill switch adds the line a
second time. Off shows every hidden line again on the next projection; a line a finished conversation stored
trimmed stays trimmed.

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
  with the same opening words, the window boundary, the kill switch, and a finished conversation rebuilt across
  a flip of the switch.
