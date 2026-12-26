-- Read-only. Bind $1 to the UTC interval start. Run in the same
-- REPEATABLE READ READ ONLY transaction as summary_cohort.sql, after it.
-- Sum every minute bucket that intersects [S, S + 15 minutes). For a
-- minute-aligned S that is exactly [S, S + 15 minutes). A start inside a
-- minute adds the rest of that minute's bucket, which is conservative: a
-- nearby deletion yields unknown, never a false zero.
SELECT coalesce(sum(n), 0)::bigint
FROM session_summary_deletions
WHERE bucket_minute >= date_bin(interval '1 minute', $1::timestamptz, timestamptz '2000-01-01 00:00:00+00')
  AND bucket_minute < $1::timestamptz + interval '15 minutes';
