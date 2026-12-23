# Merges keep sources whose audio they skipped

A merge that a person starts copies audio, then deletes its sources. The listing it copies from
skips stored objects it can't use: a damaged or missing manifest, an unknown codec, invalid times.
The merge used to delete the source anyway.

The listing now reports each skip. The merge goes on only when audio it can place covers that time,
with up to 0.1 s per object left for clock edges. Otherwise it stops before copying and keeps the
sources. Batch, playback and sync bridges list as before.

Each attempt that met a skip logs `event=conversation_merge_skipped_audio` with the outcome,
objects, seconds and reasons, and no ids. Filter `attempt=1` to count merges rather than retries.

There is no switch; revert to undo it. Code: `utils/conversations/merge_skipped_audio.py`.
