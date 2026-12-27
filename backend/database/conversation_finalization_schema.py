"""Storage names shared with readers that must not import the finalization runtime."""

from datetime import timedelta

FINALIZATION_HISTORY_TTL = timedelta(days=90)
FINALIZATION_JOBS_COLLECTION = 'conversation_finalization_jobs'
LIVE_ARCHIVE_UNCOMMITTED = 'live_archive_uncommitted'
LIVE_ARCHIVE_IDLE_RECHECK_INTERVAL = timedelta(hours=1)
