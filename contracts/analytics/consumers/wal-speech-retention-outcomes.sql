SELECT COUNT(*) AS samples,
       AVG(CASE WHEN flagged_count > 0 THEN flagged_count END) AS mean_flagged_wals_per_sample,
       AVG(CASE WHEN flagged_count > 0 THEN flagged_estimated_bytes END) AS mean_flagged_bytes_per_sample,
       SUM(flagged_early_age_removals) AS early_age_removals,
       SUM(transcript_only_early_removals) AS transcript_only_early_removals
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event = 'WAL Speech Retention Observed';
