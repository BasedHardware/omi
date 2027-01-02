"""Scan paces of the serving backend, the same for every account.

A scan's pace is one choice per process: a page of the projection sweep or of the follow-up scan
holds rows of every account. Nothing here is durable, and a new process reads at once.
"""

from config.batch_pipeline import (
    projection_followup_discovery_interval_is_set,
    projection_followup_discovery_interval_seconds,
)

# Seconds between one process's reads of old stock (the sweep's main cursor and finish page) and
# between its follow-up discovery reads.
SCAN_PACE_SECONDS = 900.0


def stock_interval_seconds() -> float:
    """Seconds between this process's reads of the projection sweep's old stock."""
    return SCAN_PACE_SECONDS


def followup_interval_seconds() -> float:
    """Seconds between this process's follow-up discovery reads; 0 reads every pass.

    ``BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS`` decides wherever it is set, and
    an explicit ``0`` reads every pass. Unset, the read follows ``SCAN_PACE_SECONDS``."""
    if projection_followup_discovery_interval_is_set():
        return projection_followup_discovery_interval_seconds()
    return SCAN_PACE_SECONDS
