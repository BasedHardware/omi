# v3 transcript size cap: real-size gate in front of the estimate cut

The SCA-2918 cap estimates each line at `3 * (json + 64)` bytes with no compression. Segment metadata
dominates that estimate (about 2.3 KB per line), so ordinary long conversations reached the 900 KiB budget
near line 400 and were cut mid-speech, while their stored `transcript_segments` field was about a
quarter of Firestore's 1,048,487-byte limit.

The estimate and its cut are unchanged. When the estimate would cut a window (the remaining stretch up to
the two-hour cut), or block an otherwise allowed resumed merge, the planner probes that window with the
writer's codec: the real `protect_segments` in strict mode on a deep copy (any failure but capacity, in the
sidecar or the timing fallback, raises), seeded same-length filler for sidecar ciphertext and a fixed
shadow expiry (no wall time), zlib JSON and the enhanced length `4 * ceil((2C + 28) / 3)`. At most
384 KiB keeps the window whole; otherwise, or on any failure, the estimate cuts exactly as before. At most
two probes run per stretch per pass (memoized by exact line keys, shared by a re-plan), and windows over
2,000 lines are never probed.

The probe sizes a pre-routing window, and ownership routing can restore evidence a capacity or conflict
drop removed (a fresh subset grew from 363 KB to 953 KB in the review's custody case). So the gate is on
only in the reconcile pass, which checks every gate-widened fresh or unlocked row before anything is
built or written: the row is built after routing and sized with the commit's own codec
(`conversations_v3_row_codec.encode_row`, transcript inline). Over 768 KiB field or 900 KiB document, that stretch
is planned again with exactly the estimate's cuts (`event=v3_transcript_size_gate_fallback`). Locked
rows, atomic segments and backfill keep main's behaviour. `event=v3_transcript_size_cap_split` is logged
only when a size cut or merge block actually happens; expect it to fall from about 1,300-1,470/day on
backend-sync to near zero.
