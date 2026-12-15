# privacywindow

After a fenced Firestore commit rotates an owner's `batch_pipeline_privacy/{sha256(uid)}`
memo token, Python's writers invalidate the batch privacy decision cache in Redis
(`backend/database/batch_privacy_write_cache.py` `invalidate_tokenless`). apid installs
`Window.Invalidate` as the docstore's `OnPrivacyCommits` observer so its writes do the same.

| Rule | Test |
| --- | --- |
| The key is `batch-privacy-write-window:v1:projects/<project>/databases/<database>:<token>`; an empty database is `(default)` | `TestKey` |
| The value is Python's `json.dumps((revision, None, None))`, the commit time in nanoseconds, with a 330 s expiry | `TestInvalidate` |
| A cell already holding a revision at or after the commit is kept, compared by its decimal digits | `TestInvalidate` |
| A cell Python could not parse is left alone and counted as an error | `TestInvalidate` |
| The marker call is bounded at 50 ms and, after a Redis error, skipped for 5 s (Python's 50 ms client and REDIS_RETRY_SECONDS); a skip counts as an error | `TestInvalidateBoundedWithBackoff` |
| Each token counts `privacy_token` committed and `privacy_window` committed, skipped_known or error | `TestInvalidate` |
