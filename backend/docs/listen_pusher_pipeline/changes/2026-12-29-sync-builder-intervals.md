# Apply recording intervals before grouping sync speech

The live builder excludes matching sync lines when an overlapping recording
carries a verified removal interval. A bounded claim preserves lines already
stored on its card. The builder checks nearby range revisions at commit and
requires a whole-line word match for unplaced sync lines. Sources awaiting
evidence stay pending with individual retry times. Independent recordings
can finish. Merge and unknown intent leave the words intact.

[Loopback builder cases](../../../tests/integration/test_builder_recording_intervals.py)
