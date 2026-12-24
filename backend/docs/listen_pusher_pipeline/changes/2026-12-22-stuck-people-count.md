# Count people with stuck recordings, not refused requests

Request and row counts improved while the same people stayed stuck. Every final answer on the
upload routes now updates a small Redis record of which files that person's phone is still being
refused, and the hourly census publishes `omi_stuck_people{symptom,cause,age}` for refused uploads,
server-held uploads and their distinct union (SCA-6004).

The answer, its latency path and custody are unchanged: recording runs after the answer is built, on
the database pool, and fails open. `BATCH_CENSUS_EXPORT_ENABLED=false` stops recording and counting.
Definitions, blind spots and read cost: [census runbook](../../runbooks/batch-stuck-census.md).
