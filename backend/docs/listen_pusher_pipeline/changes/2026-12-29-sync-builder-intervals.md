# Apply recording intervals before grouping new sync speech

The live builder excludes matching lines from an unclaimed sync recording when a
person deleted the original. It checks range revisions again at commit. Merge and
unknown intent leave the words intact. Stored recordings and prior cards are
unchanged. This adds no flag or wire change.

[Loopback builder cases](../../../tests/integration/test_builder_recording_intervals.py)
