"""Storage names shared with readers that must not import the finalization runtime."""

from datetime import timedelta

FINALIZATION_HISTORY_TTL = timedelta(days=90)
FINALIZATION_JOBS_COLLECTION = 'conversation_finalization_jobs'
