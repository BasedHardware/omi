"""Candidate-tail telemetry from job and result rows already read by projection."""

import logging
import math
from typing import Callable, TypeGuard

from prometheus_client import Counter, Histogram

from utils.batch_pipeline.capture_latency import TEXT_BUCKETS
from utils.batch_pipeline.contracts import TAIL_PRIORITY_ARM, TAIL_PRIORITY_ARMS, TAIL_PRIORITY_SERVED, WorkItem

logger = logging.getLogger(__name__)

ADMITTED_TO_TEXT = Histogram(
    'omi_batch_pipeline_sync_tail_admitted_to_text_seconds',
    'Candidate tail admission to its first text assignment commit',
    ['arm'],
    buckets=TEXT_BUCKETS,
)
PCM_END_TO_TEXT = Histogram(
    'omi_batch_pipeline_sync_tail_pcm_end_to_text_seconds',
    'Candidate tail PCM end to its first text assignment commit',
    ['arm'],
    buckets=TEXT_BUCKETS,
)
SIBLING_ORDER = Counter(
    'omi_batch_pipeline_sync_tail_sibling_order_total',
    'Completed uploads where the served tail result beat at least one earlier sibling, by outcome',
    ['outcome'],
)
for arm in TAIL_PRIORITY_ARMS:
    ADMITTED_TO_TEXT.labels(arm)
    PCM_END_TO_TEXT.labels(arm)
for outcome in ('before_earlier_sibling', 'after_or_tied', 'unknown'):
    SIBLING_ORDER.labels(outcome)


def _has_clock(value: object) -> TypeGuard[float | int]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def observe_text(item: WorkItem, clock: Callable[[], float], job: dict | None, session) -> None:
    """Observe a new text commit once per tail. Runs after the commit, so it never raises."""
    try:
        _observe_text(item, clock, job, session)
    except Exception as error:
        logger.warning('event=sync_tail_priority_metrics outcome=error exception_type=%s', type(error).__name__)


def _observe_text(item: WorkItem, clock: Callable[[], float], job: dict | None, session) -> None:
    """Once per tail, even if the unit projects in parts."""
    if job is None or (arm := job.get(TAIL_PRIORITY_ARM)) not in TAIL_PRIORITY_ARMS:
        return
    receipts = (session.entry.get('projection_parts') or {}).values()
    if any(receipt.get('conversation_id') for receipt in receipts):
        return
    now = clock()
    admitted = job.get('enqueued_at')
    if _has_clock(admitted):
        ADMITTED_TO_TEXT.labels(arm).observe(max(0.0, now - admitted))
    if _has_clock(item.capture_at) and _has_clock(item.duration_seconds):
        end = item.capture_at + item.duration_seconds
        PCM_END_TO_TEXT.labels(arm).observe(max(0.0, now - end))


def sibling_order(jobs: list[dict]) -> str | None:
    """From existing completion reads, did an earlier sibling's result land later?"""
    tail = next((job for job in jobs if job.get(TAIL_PRIORITY_ARM) == TAIL_PRIORITY_SERVED), None)
    if tail is None or (tail.get('result') or {}).get('outcome') != 'success':
        return None
    tail_start = tail.get('capture_at')
    if not _has_clock(tail_start):
        return 'unknown'
    earlier = [job for job in jobs if _has_clock(job.get('capture_at')) and job['capture_at'] < tail_start]
    if not earlier:
        return None
    tail_ready = tail.get('ready_at')
    if not _has_clock(tail_ready):
        return 'unknown'
    clocks = [job.get('ready_at') for job in earlier]
    if any(_has_clock(clock) and clock > tail_ready for clock in clocks):
        return 'before_earlier_sibling'
    if not all(_has_clock(clock) for clock in clocks):
        return 'unknown'
    return 'after_or_tied'
