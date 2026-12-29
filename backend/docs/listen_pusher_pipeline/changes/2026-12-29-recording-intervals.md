# Apply recording intervals at read time

[Conversation lifecycle](../conversation-lifecycle.md) uses the absolute recording clock for owner and shared
views, archive entries and playback pieces. A line must fit wholly outside applied and waiting intervals.
A reciprocal claim protects the intersection only for newly considered intervals. Existing restrictions remain.
The in-progress list keeps the capture identity and typed title when timing is unavailable. Finished notes
keep their existing access rules. No flag, migration or new document field is required.

See `backend/tests/integration/test_recording_intervals_emulator.py` for the synthetic route cases.
