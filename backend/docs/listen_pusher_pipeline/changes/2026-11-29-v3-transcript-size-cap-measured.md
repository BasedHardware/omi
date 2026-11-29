# v3 transcript size cap measures the stored field

The SCA-2918 cap estimated each line at `3 * (json + 64)` bytes with no compression. Segment metadata
dominates that estimate (about 2.3 KB per line), so ordinary long conversations hit the 900 KiB budget
near line 400 and were cut mid-speech, while their stored `transcript_segments` field was about a
quarter of Firestore's 1,048,487-byte limit.

The planner now measures the field the derived-row writer stores. It runs the real `protect_segments` on
a deep copy, which moves speaker provenance into one incompressible encrypted sidecar. Compressing
unprotected segments under-predicts by about half. It then applies zlib JSON and the enhanced length
`4 * ceil((2C + 28) / 3)`, the larger encoding, for every row. Sidecar ciphertext is replaced by seeded
filler of the same length, so the measure is deterministic and a cut never moves between passes.
It encodes the whole part once and searches for a cut only when that part reaches 900 KiB.

Headroom: the row's other fields are about 22-30 KB, so a 900 KiB transcript leaves margin to both the
per-property and the 1 MiB document limit. The two-hour cap, locked-row cuts and
`CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP` are unchanged. `event=v3_transcript_size_cap_split` is logged only
when the size budget cuts a part or blocks a resumed merge. Expect it to fall from about 1,300-1,470/day on
backend-sync to near zero.
