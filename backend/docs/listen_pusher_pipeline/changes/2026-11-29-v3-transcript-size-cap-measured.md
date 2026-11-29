# v3 transcript size cap: merge-only removal of size cuts the stored row does not need

The SCA-2918 cap estimates each line at `3 * (json + 64)` bytes with no compression. Segment metadata
dominates that estimate (about 2.3 KB per line), so ordinary long conversations reached the 900 KiB budget
near line 400 and were cut mid-speech, while their stored `transcript_segments` field was about a
quarter of Firestore's 1,048,487-byte limit.

Production, last 24 h (metadata only): 215 mid-speech size splits for 143 users, all made while the stretch
was still live (the first part created 25-74 minutes before the speech ended). The fix therefore acts in the
live phase, with main's append-only cutting machinery.

`planner._capped` keeps main's deterministic, append-only cuts, the two-hour cap, "every part but the last
locks", ownership and locked runs. Only where a size cut lands changes:

- the estimate budget is `TRANSCRIPT_BUDGET = 2 x 900 KiB`;
- a part also ends before its speaker evidence passes 70% of each timing-fallback cap of
  `speaker_grouping_storage` (computed per line from the compact record it writes: total 183,500 B decoded and
  275,251 B encoded, 45,875 B decoded / 68,812 B encoded per batch unit, 716 units), or before a segment id it
  already holds (the fallback binds labels by id). A row therefore never drops speaker provenance main's smaller
  rows keep.

Every row is then encoded with the commit codec (`v3/size_check`). A stretch with a row over 768 KiB field or
900 KiB document is planned with main's 900 KiB budget; a published row that fallback would cut is planned as
locked at its stored extent first. Rows are written as exactly the checked bytes. Separately, for every locked
row (`v3/locked_append`), late lines that would grow it past those limits go to a continuation row.

Logs: `event=v3_transcript_size_cap_split` and `event=v3_transcript_evidence_cap_split` (cuts),
`event=v3_transcript_size_check outcome=fallback|replan`, `event=v3_locked_late_append outcome=continuation`.
