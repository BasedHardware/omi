"""Content-free, post-commit attribution for projection quarantine writes."""

import logging
from typing import Literal, get_args

from prometheus_client import Counter

from config.policy.kill_switches import kill_switch
from utils.observability.reasons import ProjectionTimingHoldReason, ReasonFamily, reason_label

HoldReason = Literal[
    'ambiguous_generation',
    'conflict',
    'poison_head',
    'payload_contract',
    'sibling',
    'segment_over_cap',
    'transcript_clock',
]
HOLD_REASONS = frozenset(get_args(HoldReason))
TIMING_HOLDS = Counter(
    'omi_batch_pipeline_projection_timing_holds_total',
    'Batch projection quarantine receipts for invalid transcript timing.',
    ['reason'],
)
logger = logging.getLogger(__name__)


def log_projection_hold(reason: HoldReason) -> None:
    if reason in (ProjectionTimingHoldReason.SEGMENT_OVER_CAP, ProjectionTimingHoldReason.TRANSCRIPT_CLOCK):
        TIMING_HOLDS.labels(
            reason=reason_label(
                ReasonFamily.PROJECTION_TIMING_HOLD, ProjectionTimingHoldReason(reason), ProjectionTimingHoldReason
            )
        ).inc()
    if kill_switch('BATCH_PIPELINE_PROJECTION_HOLD_LOG_ENABLED', log=False):
        if reason not in HOLD_REASONS:
            raise ValueError('unregistered projection hold reason')
        logger.info('event=batch_projection outcome=quarantine_persisted hold_reason=%s', reason)
