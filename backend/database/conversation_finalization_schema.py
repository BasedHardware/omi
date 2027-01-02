"""Storage names shared with readers that must not import the finalization runtime."""

from datetime import timedelta

FINALIZATION_HISTORY_TTL = timedelta(days=90)
FINALIZATION_JOBS_COLLECTION = 'conversation_finalization_jobs'
MERGE_CLEANUP_OWED_AT = 'merge_cleanup_owed_at'
MERGE_OWNER_DELETED_AT = 'merge_owner_deleted_at'
MERGE_RESULT_MISSING_AT = 'merge_result_missing_at'
LIVE_ARCHIVE_UNCOMMITTED = 'live_archive_uncommitted'
LIVE_ARCHIVE_IDLE_RECHECK_INTERVAL = timedelta(hours=1)
