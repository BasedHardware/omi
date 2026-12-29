# Recheck missing record jobs on the next phone upload

The first file can reach [sync](../sync-and-recovery.md) before the recording
job exists. Replaying that 503 for a whole conversation could reject the
next file before archival even after the job and its coverage proof arrived.

Python and Go now skip writing and reading the conversation memo for
`record_jobs_missing`, including entries left by older workers. The original
503, signed retry eligibility, reservation waits, privacy checks and
file-specific coverage checks are unchanged. A new request still needs proof
to release local audio. This change neither starts jobs nor restores recordings.

No flag or data migration is needed. Monitor upload responses by reason and
memo outcome, admission latency and read volume. Reverting the code restores
the former short wait. The [multipart test](../../../tests/unit/test_missing_job_memo.py)
covers retries at 9, 19 and 31 seconds with a job arriving at 5 seconds,
continued absence and deletion.
