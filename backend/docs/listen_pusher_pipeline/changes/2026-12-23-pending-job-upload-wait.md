# Finished recordings with a pending job keep phones retrying (SCA-10615)

An upload finds a recording's jobs through its intake. The intake does not exist until the recording's audio is sealed
and admitted, so an expired upload got a final 409 (`record_jobs_missing`) while the recording's own job was still
`record_pending`. Pusher overload on 2026-12-22 and 12-23 left many recordings unsealed (SCA-10621).

Those uploads now get 503 `record_capture_pending` with `X-Omi-Record-Retry: missing-jobs-v1`, with or without a
session and also after finalization has started. `missing_job_retry.unadmitted_wait` reads the recording and its job in
one read-only snapshot. The job key hashes the account and the recording, and its stored owner, recording and content
must match. The refusal stands for a deleted, discarded, locked, merged, deferred or own-key recording, for cloud sync
off, 29 days after creation, for any other job state, and when the read fails. It writes nothing.

`omi_sync_upload_responses_total{reason="record_jobs_missing"}` separates the two cases by `branch`:

- `pending_open`: the audio was never sealed. `record-seal-repair` seals it once every pusher pod it names has stopped.
- `pending_closed`: sealed, not admitted yet. Usually this is a short wait.

**Not solved:** a sealed recording whose saved audio ends early cannot be admitted, and the phone may hold the only
copy of the rest. Nothing takes that audio from the upload today, so the phone keeps retrying until its job or the
29-day limit ends the wait. `RECORD_GAP_FILL` was built for this. It is off, and it skips accounts pinned to Go.

Tests: `tests/unit/test_missing_record_job_retry.py`.
