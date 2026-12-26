## Merging duplicate phone recordings

A destructive merge can now verify a gapped capture against joined PCM chunks whose
clock and boundaries differ. When a chunk start falls inside a raw run, the merge
checks the whole pack. If arrival-clock windows are also present, it checks the
affected capture session so it can avoid copying duplicate runs between chunk starts.

Each run must occur in order on sample boundaries within the same conversation.
The search consumes matched samples and carries a partial run across chunk boundaries.
The arrival-clock windows still require their own digest checks. Missing proof stops
the merge before copying or deleting either source. Playback selection is unchanged.
The merge respects the existing archive read switch and adds no rollout flag.

The synthetic hour-long cases in `backend/tests/unit/test_merge_keeps_skipped_audio.py`
exercise both storage paths and check that changing one sample preserves both originals.

Listen hashes the PCM it sends to Pusher using the socket's continuous Opus decoder.
A fresh decoder can produce different samples at a pack boundary. In that case the
merge still checks the pinned media and frame lengths, then verifies the complete
pack's streaming digest against consecutive samples starting at the next unused
position in the joined chunks. A partial pack, extra intervening samples or a
different digest stops the merge. This check adds no further storage reads.
