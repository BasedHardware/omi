# An archive still open after the live wait dead-letters at once

## What changed

- When a `client_finalize` job finds a server-batch row with no committed audio, it waits up to
  `LIVE_ARCHIVE_MAX_WAIT` (10 minutes) for the live session to commit. If the archive is still open after
  that, the finalizer now raises `ServerBatchArchiveWaitExpired`, a subclass of `ServerBatchArchiveNotClosed`.
- The worker charges that failure as `server_batch_archive_not_closed`, not `worker_failed`. It dead-letters on
  that first failure and never gets the 45-minute budget requeue (`NEVER_REQUEUE_CAUSES`).
- The conversation row code stays `final_attempt_failed`, so the terminal write (status, `finalization_status`,
  relevance, attention item) is the one the exhausted `worker_failed` budget wrote before. Dead-letter logs and
  `omi_conversation_finalization_dead_letter_total` name the new cause.
- An open archive reached without that wait (`capture_end`, or a row that never entered the wait) keeps
  `worker_failed`, its retries and its delayed requeue, because a live session may still close it.
- Nothing closes, deletes or repairs a row. The finalizer still never publishes the archive-close barrier, so
  these rows never reach the empty-recording delete.

Contract: [delayed budget requeue](../../listen_finalization_jobs.mdx).

## Why

Since Nov 7, 197 conversations failed this way on backend-sync. Each job spent about 10 worker runs: 5 tries,
a 45-minute park, then 5 more tries, before the same dead-letter. No retry can succeed because no live
session is left. A further 10,841 open rows have the same shape.

## Rollout

Ships with the next backend-sync release. No flag. Rollback is a revert.
