"""Budget helpers for the supervised backend-sync process group."""

import os

from utils.staging_fence import is_staging

STAGING_SYNC_SERVICE = 'backend-sync-staging'


def is_staging_sync_service() -> bool:
    return os.environ.get('K_SERVICE') == STAGING_SYNC_SERVICE and is_staging()


def opted_in() -> bool:
    return os.environ.get('OMI_BACKEND_SYNC_WORKERS') == '2' and staging_telemetry_enabled()


def worker_directory() -> str | None:
    return os.environ.get('OMI_SYNC_WORKER_DIRECTORY') if opted_in() else None


def staging_telemetry_enabled() -> bool:
    """Sample the local ``syncing/`` tree on both worker shapes of backend-sync and its isolated staging service."""
    return os.environ.get('K_SERVICE') == 'backend-sync' or is_staging_sync_service()


def worker_budget(total: int) -> int:
    """Split a process-local limit without changing single-worker callers."""
    return max(1, total // 2) if worker_directory() and total > 0 else total


def sidecar_port() -> int | None:
    raw_port = os.environ.get('PROMETHEUS_SIDECAR_PORT', '').strip()
    if not raw_port:
        return None
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise RuntimeError('PROMETHEUS_SIDECAR_PORT must be an integer') from exc
    if not 1 <= port <= 65535:
        raise RuntimeError('PROMETHEUS_SIDECAR_PORT must be between 1 and 65535')
    return port
