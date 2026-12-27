-- Read-only. Bind $1 to the UTC interval start. Observe current state in
-- one statement snapshot, never reconstruct an earlier cutoff from live counters.
-- No rows (including an immature window) means unknown, never a clean zero.
WITH bounds AS (
    SELECT $1::timestamptz AS lo, $1::timestamptz + interval '15 minutes' AS hi,
           statement_timestamp() AS cutoff
), cohort AS (
    SELECT s.kind, s.summary_obligated_rev AS revision, b.cutoff,
           s.summary_obligated_at AS closed, s.summary_delivered_at AS delivered,
           s.summary_disposition AS disposition, s.summary_at, s.summary_retry_at,
           s.deleted_at,
           -- Each committed first dispatch either scheduled a retry or ended
           -- the request. Reopens follow that final attempt and have their own
           -- budget in summary_attempts. NULL retries means no dispatch observed.
           s.summary_committed_retries + CASE WHEN s.summary_disposition = 'deferred'
               THEN 0 ELSE 1 END AS summary_attempts, s.summary_committed_retries
    FROM sessions s CROSS JOIN bounds b
    WHERE b.cutoff >= b.hi + interval '180 seconds'
      AND s.summary_obligated_at >= b.lo AND s.summary_obligated_at < b.hi
    UNION ALL
    -- A backlog can exceed the dispatch batch. Don't qualify a window with
    -- missing stamps, including closes served by an uninstrumented writer.
    SELECT s.kind, NULL, b.cutoff, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL
    FROM sessions s CROSS JOIN bounds b
    WHERE b.cutoff >= b.hi + interval '180 seconds'
      AND s.summary_obligated_at IS NULL
      AND LEAST(s.finished_at, s.last_chunk_at + interval '10 minutes') >= b.lo
      AND LEAST(s.finished_at, s.last_chunk_at + interval '10 minutes') < b.hi
      AND s.conversation_id IS NOT NULL AND s.revision = s.flushed AND s.revision > 0
      AND (s.summary_at IS NOT NULL OR (s.deleted_at IS NULL AND NOT EXISTS (
          SELECT FROM session_chunks c WHERE c.uid = s.uid AND c.session_id = s.session_id
          AND c.state IN ('pending', 'reserved'))))
), classified AS (
    SELECT kind, revision, cutoff, summary_attempts, summary_committed_retries,
           extract(epoch FROM delivered - closed) AS seconds,
           CASE
               WHEN revision IS NULL OR delivered < closed OR delivered > cutoff THEN 'unobserved'
               WHEN delivered <= closed + interval '180 seconds' THEN 'on_time'
               WHEN delivered IS NOT NULL THEN 'late'
               WHEN deleted_at <= cutoff OR (disposition = 'parked' AND summary_at <= cutoff) THEN 'terminal'
               WHEN summary_at IS NULL AND deleted_at IS NULL AND
                    (disposition IS NULL OR (disposition = 'deferred' AND summary_retry_at IS NOT NULL)) THEN 'pending'
               ELSE 'unobserved'
           END AS outcome
    FROM cohort
)
SELECT cutoff, kind, revision, count(*) AS eligible,
       count(*) FILTER (WHERE outcome = 'on_time') AS on_time,
       count(*) FILTER (WHERE outcome = 'late') AS late,
       count(*) FILTER (WHERE outcome = 'pending') AS pending,
       count(*) FILTER (WHERE outcome = 'terminal') AS terminal,
       count(*) FILTER (WHERE outcome = 'unobserved') AS unobserved,
       coalesce(sum(summary_attempts), 0) AS committed_attempts,
       coalesce(sum(summary_committed_retries), 0) AS committed_retries,
       percentile_cont(ARRAY[0.5, 0.9]) WITHIN GROUP (ORDER BY seconds)
           FILTER (WHERE outcome IN ('on_time', 'late')) AS delivery_seconds_p50_p90
FROM classified GROUP BY cutoff, kind, revision ORDER BY kind, revision;
