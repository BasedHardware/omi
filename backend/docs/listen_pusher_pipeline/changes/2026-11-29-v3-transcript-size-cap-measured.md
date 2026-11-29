# v3 transcript size cap measures the stored field

The SCA-2918 cap estimated each line at `3 * (json + 64)` bytes with no compression. Segment metadata
dominates that estimate (about 2.3 KB per line), so ordinary long conversations hit the 900 KiB budget
near line 400 and were cut mid-speech, while their stored `transcript_segments` field was about a
quarter of Firestore's 1,048,487-byte limit.

The planner now measures the field the derived-row writer stores: speaker provenance sidecars, zlib JSON,
then enhanced hex + AES-GCM base64 (the larger encoding, since the row's level is known only at build).
It encodes the whole part once and binary-searches a cut only when that part reaches 900 KiB. The two-hour
cap, locked-row cuts and `CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP` are unchanged. `event=v3_transcript_size_cap_split`
is logged only when the size budget actually cuts a part or blocks a resumed merge; expect it to drop from
roughly 1,300-1,470/day on backend-sync to near zero.
