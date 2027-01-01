"""Read limits for sync status polls."""

import os


def status_read_deadline_seconds() -> float:
    # ops_kill: 0 restores the SDK defaults. Keep configuration below the 30s GET cutoff.
    try:
        seconds = float(os.getenv('SYNC_STATUS_READ_DEADLINE_SECONDS', '8'))
    except ValueError:
        seconds = 8
    return seconds if 0 <= seconds < 30 else 8
