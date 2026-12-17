"""Environment-backed HTTP request timeout configuration."""

import os


def sync_jobs_run_timeout() -> str | int:
    """Return the shared budget for sync-job and batch-census requests."""
    return os.environ.get('HTTP_SYNC_JOBS_RUN_TIMEOUT', 1500)
