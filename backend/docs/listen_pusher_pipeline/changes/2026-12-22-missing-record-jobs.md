# Keep the phone copy retryable while its Record has no jobs

At the one-hour deadline both multipart endpoints used to turn a missing
job into a terminal recording conflict. This parked a local file even when
its authenticated session still pointed to the same unfinished recording.

The [record admission contract](../record-admission.md) now gives a matching
open mobile reservation a paced 503 until day 29 from server creation.
The archive hook still runs before this decision. There is no claim of
coverage, new dispatch, forced close or change to audio retention. A device
that has already stopped uploading cannot be awakened by this response.

No flag changes. Inspect the existing response counts for
`record_jobs_missing` and check whether the original recordings acquire units.
More 503s alone would only show that the phones are retaining the files.
Revert the change to restore the previous deadline. No data migration.
