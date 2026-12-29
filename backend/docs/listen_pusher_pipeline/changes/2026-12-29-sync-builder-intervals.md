# Apply recording intervals before grouping sync speech

The live builder excludes matching unclaimed lines when a person deleted the
original. It keeps existing claims and checks nearby range revisions at commit.
Unplaced sync lines require a whole-line word match. A recording awaiting
evidence stays pending while independent recordings can finish. Merge and
unknown intent leave the words intact. This adds no flag or wire change.

[Loopback builder cases](../../../tests/integration/test_builder_recording_intervals.py)
