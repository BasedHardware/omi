"""Budget helpers for the supervised backend-sync process group."""

import os


def opted_in() -> bool:
    return os.environ.get('K_SERVICE') == 'backend-sync' and os.environ.get('OMI_BACKEND_SYNC_WORKERS') == '2'


def worker_directory() -> str | None:
    return os.environ.get('OMI_SYNC_WORKER_DIRECTORY') if opted_in() else None


def staging_telemetry_enabled() -> bool:
    """The local ``syncing/`` tree exists only on the backend-sync service, in both worker shapes."""
    return os.environ.get('K_SERVICE') == 'backend-sync'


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
