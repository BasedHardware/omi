# Summary progress during manual generation

[Summary progress streams](../conversation-lifecycle.md#summary-progress-streams) expose generation progress on detail open and add an opt-in streaming POST for manual generation. Existing clients can keep using JSON reprocess. No new flag or background worker behavior is required.

[Synthetic route and model tests](../../../tests/unit/test_reprocess_stream.py) cover protected titles, template deltas, transcription waits, claim conflicts and settlement on disconnect.
