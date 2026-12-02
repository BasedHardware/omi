"""Scan paces of the serving backend: rule ``batch_scan_pace``, one switch for every account.

A scan's pace is one choice per process: a page of the projection sweep or of the follow-up scan
holds rows of every account, so it cannot be switched for some accounts and not for others. It
therefore has a rule of its own, apart from the per-account rule ``commit_wake``, and that rule is
read as on only when it admits every account (``reliability_experiments.enabled_for_everyone``:
active, at 100 %, nobody denied). An allow list alone does not switch it.

Off reads as interval 0, which is today's behaviour: every pass reads everything. Nothing here is
durable. Intended order: ``commit_wake`` for every account first, then this rule.
"""

from config import reliability_experiments
from config.batch_pipeline import (
    projection_followup_discovery_interval_is_set,
    projection_followup_discovery_interval_seconds,
)

# Seconds between one process's reads of old stock (the sweep's main cursor and finish page) and
# between its follow-up discovery reads, while the rule is on.
SCAN_PACE_SECONDS = 300.0


def scan_pace_seconds() -> float:
    """``SCAN_PACE_SECONDS`` while rule batch_scan_pace is on, else 0."""
    if reliability_experiments.enabled_for_everyone(reliability_experiments.BATCH_SCAN_PACE_FLAG_KEY):
        return SCAN_PACE_SECONDS
    return 0.0


def stock_interval_seconds() -> float:
    """Seconds between this process's reads of the projection sweep's old stock; 0 reads every pass."""
    return scan_pace_seconds()


def followup_interval_seconds() -> float:
    """Seconds between this process's follow-up discovery reads; 0 reads every pass.

    ``BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS`` keeps its meaning wherever it
    is set: a set value decides, and an explicit ``0`` reads every pass whatever the rule says (the
    setting's own documented rollback). Unset, the read follows the rule."""
    if projection_followup_discovery_interval_is_set():
        return projection_followup_discovery_interval_seconds()
    return scan_pace_seconds()
