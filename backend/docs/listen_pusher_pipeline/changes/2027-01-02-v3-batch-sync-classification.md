# Classify a batch recording once per projection pass

During [v3 conversation projection](../conversations-v3.md#recording-derived-conversations-v3),
deciding whether a live target absorbed a device upload can require reading its entire transcript.
Repeating that scan for every batch segment blocked the integration event loop on long captures.

Deletion checks, outline generation, retained-card rebuilds and legacy reads each reuse the
recording-level decision for one pass.
Segment scopes still determine which lines can cover a copy. The next pass reads the current recording
again. This ships with the Python backend and keeps the existing sync repeat flag and storage format.

The [large capture regression](../../../tests/unit/test_conversations_v3_sync_repeats.py) checks
scan counts, retained text and reclassification after live speech arrives.
The [mixed recording regression](../../../tests/unit/test_builder_recording_intervals.py) checks
that deletion evidence and legacy reads each omit only the repeated batch line.
