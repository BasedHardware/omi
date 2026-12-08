# Projection consumer: invalid raw packs are a kept disposition

The first standalone projection consumer pass after the SCA-6848 cutover
(2026-12-05 16:07Z) failed with 60 `ValueError` outcomes in 74 attempts, and
the jobs were rolled back. A read-only reproduction on the owner's own oldest
markers showed `capture frames overlap` from strict raw validation. The packs
have 2–5 overlaps of 10–29 s each against a 1 ms tolerance, so every retry
fails the same way.

A `ValueError` from `rebuild()` is now counted as `raw_invalid` and no longer
fails the pass. The marker was already rotated to the tail before rebuild, and
it is kept. The same sample shows the debt is real: for most of these
conversations the live, non-strict projection holds 2–28 times more audio files
than the stored `audio_files`. Settling it needs a separate projection policy
(SCA-6562). Other exceptions still count as `error`. No deletion, flag or image
behavior changes beyond the consumer's disposition.

Unit tests cover the kept disposition for young and old markers.
