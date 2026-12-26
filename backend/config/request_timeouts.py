"""Environment-backed HTTP request timeout configuration."""

import os

DEFAULT_SYNC_JOBS_RUN_TIMEOUT_SECONDS = 1_500
SYNC_JOBS_TIMEOUT_PATHS = ('/v2/sync-jobs/run', '/v2/batch-census/run')


def sync_jobs_path_timeouts() -> dict[str, str | int]:
    """Return the shared timeout override for sync-job and census routes."""
    timeout = os.environ.get('HTTP_SYNC_JOBS_RUN_TIMEOUT', DEFAULT_SYNC_JOBS_RUN_TIMEOUT_SECONDS)
    return {path: timeout for path in SYNC_JOBS_TIMEOUT_PATHS}
