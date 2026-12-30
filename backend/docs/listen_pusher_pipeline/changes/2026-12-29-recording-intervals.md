# Apply recording intervals at read time

[Conversation lifecycle](../conversation-lifecycle.md) uses the absolute recording clock for owner and shared
views, archive entries and playback pieces. A line must fit wholly outside applied and waiting intervals.
A reciprocal claim protects the intersection only for newly considered intervals. Existing restrictions remain.
The in-progress list keeps the capture identity and typed title when timing is unavailable. Finished notes
keep their existing access rules. No flag, migration or new document field is required.

See `backend/tests/integration/test_recording_intervals_emulator.py` for the synthetic route cases.

For a phone copy on another source, require a matching timed phrase, an explicit person record and a
later card creation time. The first outline uses the current time. A page checks each range field
separately. Above 64 matches on either field it also reads the page window with a day of lead time, up
to eight pages of 129 records. An earlier, longer recording outside both samples may be missed. Offsets
are compared as stored.

When copy evidence is unavailable, every reader keeps the stored lines and an export is marked incomplete.
Sources that were read still apply. A source without lines is skipped. The builder waits for a failed
lookup for up to ten minutes after the oldest recording became due, then uses the stored lines.
