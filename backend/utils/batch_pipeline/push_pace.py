"""Scan paces of the serving backend: rule ``batch_scan_pace``, one switch for every account.

A scan's pace is one choice per process: a page of the projection sweep or of the follow-up scan
holds rows of every account, so it cannot be switched for some accounts and not for others. It
therefore has a rule of its own, apart from the per-account rule ``commit_wake``, and that rule is
read as on only when it admits every account (``reliability_experiments.enabled_for_everyone``:
active, at 100 %, nobody denied). An allow list alone does not switch it.

Off reads as interval 0, which is today's behaviour: every pass reads everything. Nothing here is
durable. Intended order: ``commit_wake`` for every account first, then this rule.

The interval is the rule's own: its payload may carry ``{"interval_seconds": N}`` with N from
``SCAN_PACE_MIN_SECONDS`` to ``SCAN_PACE_MAX_SECONDS``. No payload, one that is not that JSON object,
or a value outside those bounds keeps ``SCAN_PACE_SECONDS``, so a typing mistake can neither switch
the pace off nor stretch it. The payload is read with the rule, through the same "admits everyone"
read, and so changes without a deploy.
"""

import json
import logging
import math

from config import reliability_experiments
from config.batch_pipeline import (
    projection_followup_discovery_interval_is_set,
    projection_followup_discovery_interval_seconds,
)

logger = logging.getLogger(__name__)

# Seconds between one process's reads of old stock (the sweep's main cursor and finish page) and
# between its follow-up discovery reads, while the rule is on and its payload names no other value.
SCAN_PACE_SECONDS = 300.0
# What the rule's payload may name. Below the floor a pace skips no pass (the serving tick itself is
# never shorter than 10 s); the ceiling is the one the follow-up setting has always had.
SCAN_PACE_MIN_SECONDS = 10.0
SCAN_PACE_MAX_SECONDS = 900.0
PAYLOAD_FIELD = 'interval_seconds'

# The last payload this process reported, so a rule edit is logged once and not on every pass.
_reported: list[str | None] = [None]


def rule_interval_seconds(payload: str | None) -> float:
    """The interval a batch_scan_pace payload names, or ``SCAN_PACE_SECONDS`` when it names none it may."""
    interval, accepted = SCAN_PACE_SECONDS, payload is None
    if payload is not None:
        try:
            value = json.loads(payload)
            value = value.get(PAYLOAD_FIELD) if isinstance(value, dict) else None
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
                and SCAN_PACE_MIN_SECONDS <= value <= SCAN_PACE_MAX_SECONDS
            ):
                interval, accepted = float(value), True
        except Exception:
            # Any text an operator can type: not JSON, nested past the parser's depth, a number too
            # large to compare. None of it may reach the scan that asks.
            interval, accepted = SCAN_PACE_SECONDS, False
    if payload != _reported[0]:
        _reported[0] = payload
        # Seconds only: the payload is an operator's text and is not echoed. A payload that was
        # removed is reported too, so the return to the default is as visible as the edit before it.
        logger.log(
            logging.INFO if accepted else logging.WARNING,
            'event=batch_scan_pace outcome=%s interval_seconds=%g',
            'default' if payload is None else 'payload' if accepted else 'payload_ignored',
            interval,
        )
    return interval


def scan_pace_seconds() -> float:
    """The rule's interval while rule batch_scan_pace is on (``rule_interval_seconds``), else 0."""
    key = reliability_experiments.BATCH_SCAN_PACE_FLAG_KEY
    if reliability_experiments.enabled_for_everyone(key):
        return rule_interval_seconds(reliability_experiments.payload_for_everyone(key))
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
