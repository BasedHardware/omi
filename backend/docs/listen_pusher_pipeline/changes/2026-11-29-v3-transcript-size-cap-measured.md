# v3 transcript size cap: merge-only removal of size cuts the stored row does not need

The SCA-2918 cap estimates each line at `3 * (json + 64)` bytes with no compression. Segment metadata
dominates that estimate (about 2.3 KB per line), so ordinary long conversations reached the 900 KiB budget
near line 400 and were cut mid-speech, while their stored `transcript_segments` field was about a
quarter of Firestore's 1,048,487-byte limit.

The planner is main's, cut for cut. It only records which of its boundaries were made by the size budget
alone (`planner.windows(size_cuts=...)`: the `_capped` size break and the resumed-topic size block).
A stored row that owns lines on both sides of one of them was merged by an earlier pass: it is planned as
locked at its stored extent (main's locked-run rule), so no plan moves published speech out of it and later
speech starts a new row. When a pass has size cuts, `v3/size_merge` plans once more with them not made
(`keep`); a window kept whole that would pass two hours ends at its last kept size cut (one of main's). It
builds those rows through the same path as the commit and takes the plan for a stretch only if every
boundary is one of main's and every dropped boundary is a size cut, the merged row keeps at least the speaker
placements main's rows keep (the commit codec's round trip: `protect_segments`, decode, `reveal_segments`),
the merged row is fresh or rewrites an unlocked row, and every row of the plan, merged or not, encodes with
the commit's codec (transcript inline) to at most 400 KiB field and 480 KiB document
(`utils/firestore_document_size`, nested maps included). At those limits a later late append as large as the
row itself, through main's locked-row path, still fits Firestore's limits. Every row of a taken plan carries
its encoding and `commit_projection` writes exactly those bytes on every attempt. A sibling row that fails
means main's rows; a stretch that fails keeps main's cuts; the attempt's side effects run only for rows it
returns. Backfill keeps main's behaviour. Expect `event=v3_transcript_size_cap_split` to stay (main still makes
every cut). Each judged merge logs `event=v3_transcript_size_merge
outcome=merged|kept_oversize|kept_error|kept_locked|kept_evidence|kept_sibling parts=<main parts joined>
field_bytes=<int> doc_bytes=<int>` (no uid, no content; bytes are 0 when not measured).
