"""How long captured speech takes to become text in its conversation, split by rollout cohort.

One sample per unit part whose transcript this process has just committed into a conversation: the end of the
captured audio (``capture_at + duration_seconds``, the phone's clock for a phone file) to the commit. It covers the
whole wait a person sees for their words: the phone's upload, admission, transcription and the write. Silence, replays,
holds and quarantines are not observed.

``rollout`` says how many of the recording-reliability rollouts the owner is admitted to: ``all``, ``some`` or
``none``. The flag store buckets each rule separately, so at a partial percentage most accounts are ``some``; an
allow-list stage and a full rollout read as ``all`` against ``none``. A process without a flag store reads ``none``.

``omi_batch_pipeline_admitted_to_text_seconds`` is the server's share of that wait for the same units: admission of
the upload (the job row's ``enqueued_at``) to the commit. ``arrival`` says how old the audio already was when the
server admitted it: ``on_time`` (within the fresh bar, 10 minutes), ``late`` (up to 6 hours) or ``backlog`` (older:
a phone or pendant that held its files and then sent them together). Capture-to-text cannot answer "how fast do we
work through audio that arrived late", because for such audio it is almost all time spent on the device.

``served`` says which queue class the unit's job row carries at the write: ``fresh``, ``recent``, ``deep`` or ``backlog``, or
``promoted`` for a just-recorded upload that experiment ``fresh_class_for_new_audio`` put in the fresh ring
while it stayed admitted as recent. A promoted unit whose promotion ended at a retry stays in ``promoted``, so
its slow tail is not moved into the series it is compared with. Compare ``promoted`` with ``recent`` at
``arrival="on_time"`` to read that experiment. The label is the row's class, not who transcribed the unit: a
vendor-route unit, or one the vendor overflow pump moved out of the GPU queue, keeps it (a promoted unit a
vendor transcribed still reads ``promoted``).

Observation never fails the write it follows.
"""

from __future__ import annotations

import logging
import math

from prometheus_client import Histogram

from config import reliability_experiments
from config.batch_pipeline import FRESH_CAPTURE_LAG_SECONDS, Priority

logger = logging.getLogger(__name__)

ROLLOUTS = ('all', 'some', 'none')
TEXT_BUCKETS = (5, 10, 20, 30, 60, 120, 300, 600, 1800, 3600, 21600, 86400)
PRIORITY_NAMES_BY_VALUE = {int(priority): priority.name.lower() for priority in Priority}
# Old audio drained from a pendant or a stalled phone arrives hours or days late: the top buckets keep
# that tail readable instead of folding it into +Inf.
CAPTURE_TO_TEXT = Histogram(
    'omi_batch_pipeline_capture_to_text_seconds',
    'End of captured audio to its transcript committed into a conversation, by rollout cohort',
    ['rollout'],
    buckets=(*TEXT_BUCKETS, 172800, 345600, 604800, 1209600, 2592000),
)
ARRIVALS = ('on_time', 'late', 'backlog')
# The phone sends audio under 6 hours old newest first and older audio oldest first; the same bound splits here.
BACKLOG_LAG_SECONDS = 21600.0
ADMITTED_TO_TEXT = Histogram(
    'omi_batch_pipeline_admitted_to_text_seconds',
    'Server admission of a batch unit to its transcript committed into a conversation, by how late the audio '
    'arrived, by rollout cohort and by the queue class that served it',
    ['arrival', 'rollout', 'served'],
    buckets=TEXT_BUCKETS,
)
ADMITTED_TO_TEXT_BY_PRIORITY = Histogram(
    'omi_batch_pipeline_admitted_to_text_by_priority_seconds',
    'Server admission of a batch unit to its transcript committed into a conversation, by lease priority',
    ['priority'],
    buckets=TEXT_BUCKETS,
)
SERVED = (*PRIORITY_NAMES_BY_VALUE.values(), 'promoted')
for rollout in ROLLOUTS:
    CAPTURE_TO_TEXT.labels(rollout)
    for arrival in ARRIVALS:
        # The other classes export their series from the first unit they serve.
        ADMITTED_TO_TEXT.labels(arrival, rollout, 'recent')


def rollout_cohort(uid: str | None) -> str:
    """``all``, ``some`` or ``none`` of the registered rollouts are on for this account."""
    answers = [reliability_experiments.enabled(name, uid) for name in reliability_experiments.EXPERIMENTS]
    if answers and all(answers):
        return 'all'
    return 'some' if any(answers) else 'none'


def arrival_class(lag_seconds: float) -> str:
    """How old the audio was at admission. A phone clock ahead of the server (negative lag) is on time."""
    if lag_seconds <= FRESH_CAPTURE_LAG_SECONDS:
        return 'on_time'
    return 'late' if lag_seconds <= BACKLOG_LAG_SECONDS else 'backlog'


def served_class(job: dict | None) -> str:
    """The class the row sits in; ``promoted`` when it was put ahead of the class it was admitted with.

    A row lowered by age keeps an admitted class ahead of its own. Only a promotion leaves one behind it
    (while promoted) or equal to it (after the promotion ended at a requeue).
    """
    priority = (job or {}).get('priority')
    if not isinstance(priority, int) or isinstance(priority, bool) or priority not in PRIORITY_NAMES_BY_VALUE:
        return 'recent'
    if priority == Priority.BACKLOG:
        return 'backlog'
    admitted = (job or {}).get('admitted_priority')
    if type(admitted) is int and admitted >= priority:
        return 'promoted'
    return PRIORITY_NAMES_BY_VALUE[priority]


def observe(item, uid: str | None, now: float, job: dict | None = None) -> None:
    try:
        captured = float(item.capture_at) + float(item.duration_seconds)
        seconds = float(now) - captured
        if not math.isfinite(seconds):
            return
        rollout = rollout_cohort(uid)
        # A phone clock ahead of the server gives a small negative wait; it is still a delivered unit.
        CAPTURE_TO_TEXT.labels(rollout).observe(max(0.0, seconds))
        admitted = (job or {}).get('enqueued_at')
        if isinstance(admitted, (int, float)) and not isinstance(admitted, bool) and math.isfinite(admitted):
            latency = max(0.0, float(now) - admitted)
            ADMITTED_TO_TEXT.labels(arrival_class(admitted - captured), rollout, served_class(job)).observe(latency)
            # The scheduler leases the job's effective priority; admitted_priority is its original class.
            raw_priority = (job or {}).get('priority')
            priority = 'unknown'
            if isinstance(raw_priority, int) and not isinstance(raw_priority, bool):
                priority = PRIORITY_NAMES_BY_VALUE.get(int(raw_priority), 'unknown')
            ADMITTED_TO_TEXT_BY_PRIORITY.labels(priority).observe(latency)
    except Exception as error:
        logger.warning('event=capture_to_text outcome=error exception_type=%s', type(error).__name__)
