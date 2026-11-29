# v3 transcript size cap: real-size gate in front of the estimate cut

The SCA-2918 cap estimates each line at `3 * (json + 64)` bytes with no compression. Segment metadata
dominates that estimate (about 2.3 KB per line), so ordinary long conversations reached the 900 KiB budget
near line 400 and were cut mid-speech, while their stored `transcript_segments` field was about a
quarter of Firestore's 1,048,487-byte limit.

The estimate and its cut are unchanged. When the estimate would cut a window (the remaining stretch up to
the two-hour cut), or block a resumed merge, the planner measures that window once with the writer's
codec: the real `protect_segments` on a deep copy (provenance moves into an incompressible encrypted
sidecar; seeded same-length filler keeps the measure deterministic), zlib JSON, and the enhanced length
`4 * ceil((2C + 28) / 3)` for every row. At most 512 KiB keeps the window whole. Otherwise, or if the
measure fails (any probe error, including evidence encryption), the estimate cuts exactly as before.

512 KiB is half the property limit. It absorbs a routed subset regaining evidence after the window
crossed sidecar capacity (about +165 KB measured), late speech, the row's other fields and standard vs
enhanced encoding. Two hours of dense speech stores at about 540 KB, where the two-hour cap cuts anyway.
No measurement runs unless the estimate exceeds the budget. `event=v3_transcript_size_cap_split` is
logged only when a size cut or merge block actually happens; expect it to fall from about
1,300-1,470/day on backend-sync to near zero.
