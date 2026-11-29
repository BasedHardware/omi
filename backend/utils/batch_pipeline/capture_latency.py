"""How long captured speech takes to become text in its conversation, split by rollout cohort.

One sample per unit part whose transcript this process has just committed into a conversation: the end of the
captured audio (``capture_at + duration_seconds``, the phone's clock for a phone file) to the commit. It covers the
whole wait a person sees for their words: the phone's upload, admission, transcription and the write. Silence, replays,
holds and quarantines are not observed.

``rollout`` says how many of the recording-reliability rollouts the owner is admitted to: ``all``, ``some`` or
``none``. The flag store buckets each rule separately, so at a partial percentage most accounts are ``some``; an
allow-list stage and a full rollout read as ``all`` against ``none``. A process without a flag store reads ``none``.

Observation never fails the write it follows.
"""

from __future__ import annotations

import logging
import math

from prometheus_client import Histogram

from config import reliability_experiments

logger = logging.getLogger(__name__)

ROLLOUTS = ('all', 'some', 'none')
# Old audio drained from a pendant or a stalled phone arrives hours or days late: the top buckets keep
# that tail readable instead of folding it into +Inf.
CAPTURE_TO_TEXT = Histogram(
    'omi_batch_pipeline_capture_to_text_seconds',
    'End of captured audio to its transcript committed into a conversation, by rollout cohort',
    ['rollout'],
    buckets=(5, 10, 20, 30, 60, 120, 300, 600, 1800, 3600, 21600, 86400),
)
for rollout in ROLLOUTS:
    CAPTURE_TO_TEXT.labels(rollout)


def rollout_cohort(uid: str | None) -> str:
    """``all``, ``some`` or ``none`` of the registered rollouts are on for this account."""
    answers = [reliability_experiments.enabled(name, uid) for name in reliability_experiments.EXPERIMENTS]
    if answers and all(answers):
        return 'all'
    return 'some' if any(answers) else 'none'


def observe(item, uid: str | None, now: float) -> None:
    try:
        seconds = float(now) - (float(item.capture_at) + float(item.duration_seconds))
        if not math.isfinite(seconds):
            return
        # A phone clock ahead of the server gives a small negative wait; it is still a delivered unit.
        CAPTURE_TO_TEXT.labels(rollout_cohort(uid)).observe(max(0.0, seconds))
    except Exception as error:
        logger.warning('event=capture_to_text outcome=error exception_type=%s', type(error).__name__)
