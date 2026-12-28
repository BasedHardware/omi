# Read compact playback spans before any writer publishes them

The Firestore-only [span format](../../../models/playback_spans.py) leaves the list, file ids,
aliases, durations and exact chunk lookup keys intact. Python and Go expand the span pairs before validating
detail responses, checking coverage or hashing a playback source. A card may copy a compact alias. Rendering
still requires the current recording, its claim and its deletion intervals.

This release writes no new format. Deploy it everywhere first and keep it available as the rollback target.
Exercise the Python emulator window tests and Go playback and detail fixtures with both formats before enabling a writer.
