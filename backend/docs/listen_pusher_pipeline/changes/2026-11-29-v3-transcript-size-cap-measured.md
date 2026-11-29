# v3 transcript size cap: merge-only removal of size cuts the stored row does not need

The SCA-2918 cap estimates each line at `3 * (json + 64)` bytes with no compression. Segment metadata
dominates that estimate (about 2.3 KB per line), so ordinary long conversations reached the 900 KiB budget
near line 400 and were cut mid-speech, while their stored `transcript_segments` field was about a
quarter of Firestore's 1,048,487-byte limit.

The planner is main's, cut for cut. It only records which of its boundaries were made by the size budget
alone (`planner.windows(size_cuts=...)`: the `_capped` size break and the resumed-topic size block).
When a pass has such cuts, `v3/size_merge` plans once more with them not made (`keep`) and builds those
rows through the same path as the commit (prior match, inheritance, recognition, stamping). A window kept whole that
would pass two hours ends at its last kept size cut (one of main's), so stretches over two hours still merge
between main's cuts. It takes that plan for a stretch only if every boundary is one of main's and every dropped boundary is a size cut (so the
two-hour cap counted from an earlier start can never add a cut), each merged row exists and is fresh or
rewrites an unlocked row, and each merged row encodes with the commit's codec (transcript inline) to at
most 768 KiB field and 900 KiB document (`utils/firestore_document_size`, nested maps included). The merged
row carries that encoding and `commit_projection` writes exactly those bytes on every attempt. Any other
outcome keeps main's rows; the merge attempt's side effects run only for rows it returns. Backfill keeps
main's behaviour. Expect `event=v3_transcript_size_cap_split` to stay (main still makes every cut). Each merged row
the final-row check judges logs `event=v3_transcript_size_merge outcome=merged|kept_oversize|kept_error|kept_locked
parts=<main parts joined> field_bytes=<int> doc_bytes=<int>` (no uid, no content; bytes are 0 when not measured).
