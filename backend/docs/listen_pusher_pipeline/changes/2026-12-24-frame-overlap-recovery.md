# Bound the coverage wait for overlapping capture frames

On an enforced Record WAL upload, a live frame table that overlaps by more than
the existing 1 ms tolerance yields `frame_overlap`. Reading the same table again
cannot fix its ordering. PCM comparison still runs. A miss uses the existing
`audio_coverage_unproven` wait, including its one-hour limit and eligible
[exact-file recovery](../sync-and-recovery.md). An overlap never proves coverage
or permits discarding the local original.

No flag, timeout, shadow, or rollover policy changes. Tests exercise 2 ms and
200 ms overlaps, repeat reads, PCM success, expiry, and deletion during recovery.
