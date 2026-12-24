# Go-pinned owners also wait for an open recording's jobs

An expired upload for an open recording with no jobs got a paced 503 when
Python owned the account and a 409 when the account was pinned to Go. Released
phones can park a file on that 409 even though closing the recording still
creates its jobs.

The [record admission contract](../record-admission.md) now gives both the
same 503. For a pinned owner it applies only while the recording is
`in_progress` and has no Go `native_record` fence. The partial-retry writer and
gap fill stay off for these owners, so waiting creates no Python custody.
Once the recording closes without jobs, or reaches day 29 from server
creation, the answer is the 409 again. Python-owned accounts are unchanged.

No flag or data migration. Revert the change to restore the earlier 409.
