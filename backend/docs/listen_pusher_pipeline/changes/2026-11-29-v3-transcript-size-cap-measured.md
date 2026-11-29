# v3 transcript size cap: merge-only removal of size cuts the stored row does not need

The SCA-2918 cap estimates each line at `3 * (json + 64)` bytes with no compression. Segment metadata
dominates that estimate (about 2.3 KB per line), so ordinary long conversations reached the 900 KiB budget
near line 400 and were cut mid-speech, while their stored `transcript_segments` field was about a
quarter of Firestore's 1,048,487-byte limit.

The planner is main's, cut for cut. It only records which of its boundaries were made by the size budget
alone (`planner.windows(size_cuts=...)`). When a pass has size cuts, `v3/size_merge` plans once more with them
not made (`keep`; a kept window that would pass two hours ends at its last kept cut), builds those rows through
the commit's path and takes the plan for a stretch only if every boundary is one of main's, every merged row
commits final in this pass (live and provisional cards grow exactly as on main), every row of the plan encodes
to at most 400 KiB field and 480 KiB document, and every line occurrence decodes to exactly the speaker
provenance (provider, unit, label, timing store) of main's rows. Every row of a taken plan carries its encoding
and `commit_projection` writes exactly those bytes. Otherwise main's rows.

Separately, for every locked row (`v3/locked_append`): late lines that would grow it past 768 KiB field or 900
KiB document go to a new continuation row; the locked row keeps its published lines and claims.

Logs: `event=v3_transcript_size_cap_split` (main's cuts, unchanged), `event=v3_transcript_size_merge
outcome=merged|kept_oversize|kept_error|kept_locked|kept_live|kept_sibling|kept_provenance parts=<n>
field_bytes=<int> doc_bytes=<int>`, `event=v3_locked_late_append outcome=continuation field_bytes doc_bytes`.
