# Keep eligible coverage waits reachable until signed recovery

The [one-hour custody check](../record-admission.md#durable-live-and-desktop-record-admission-dark)
could permanently park a WAL before the phone could request its daily recovery grant.
A client advertising `X-Omi-Wal-Coverage: 1` in the existing recovery cohort can
now receive a paced 503 for a strict coverage miss or its exact negative memo.
This requires an addressable, closed Python record with a completed canonical
receipt, committed units in the current privacy generation, and files eligible
for settlement. Retained records, existing handoffs and Go pins are excluded.

The first Redis observation for each file survives rebundling. An unsigned
upload returns to 409 at the earliest of 24 hours from first wait or capture
day 28 across its files. Missing evidence on readback also closes the exception.
Only the existing signed, single-file route can request recovery custody.
A wait never acknowledges bytes or changes billing. Existing parks stay in place.

No flag changes. Setting the recovery cohort to zero disables the exception.
[HTTP regression tests](../../../tests/unit/test_wal_retry_precheck.py) cover
the multipart wait, memo hit, metadata probe and signed replay.
