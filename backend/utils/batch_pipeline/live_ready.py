"""Capture-clock queue sample for the worker's Firestore jobs collection."""

import math
import time
from dataclasses import dataclass
from typing import Iterable, cast

from google.cloud.firestore import FieldFilter, transactional

from config.batch_pipeline import live_window_seconds
from database.batch_pipeline_store import is_admissible_ready
from utils.batch_pipeline.contracts import MAX_CAPTURE_DURATION_SECONDS

READ_DEADLINE_SECONDS = 8.0


def _remaining_timeout(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('live-ready read deadline exceeded')
    return remaining


@dataclass(frozen=True)
class LiveReady:
    units: int
    oldest_age_seconds: float
    unmeasured_units: int


def summarize(jobs: Iterable[dict], now: float, window: int, unmeasured: int) -> LiveReady:
    units = 0
    oldest_end = math.inf
    for job in jobs:
        if job.get('state') != 'ready' or not is_admissible_ready(job, now):
            continue
        if job.get('capture_time_trust') == 'untrusted':
            continue
        capture = job.get('capture_at')
        duration = job.get('duration_seconds')
        if type(capture) not in (int, float) or type(duration) not in (int, float):
            continue
        capture = cast(float, capture)
        duration = cast(float, duration)
        if not 0 <= capture < math.inf or not 0 < duration <= MAX_CAPTURE_DURATION_SECONDS:
            continue
        ended = capture + duration
        if now - ended <= window:
            units += 1
            oldest_end = min(oldest_end, ended)
    return LiveReady(units, now - oldest_end if units else 0.0, unmeasured)


def sample_live_ready(client, namespace: str, now: float) -> LiveReady:
    deadline = time.monotonic() + READ_DEADLINE_SECONDS
    window = live_window_seconds()
    due = (
        client.collection(f'{namespace}_jobs')
        .where(filter=FieldFilter('state', '==', 'ready'))
        .where(filter=FieldFilter('merge_pending', '==', True))
        .where(filter=FieldFilter('compute_decision.outcome', 'in', ['unattempted', 'allowed']))
        .where(filter=FieldFilter('available_at', '<=', now))
    )

    @transactional
    def read(transaction):
        def count(query):
            value = (
                query.count().get(transaction=transaction, retry=None, timeout=_remaining_timeout(deadline))[0][0].value
            )
            # The pinned SDK may decode an integer zero as a double zero.
            if type(value) not in (int, float) or (type(value) is float and value != 0) or value < 0:
                raise ValueError('invalid ready count')
            return int(value)

        measured = (
            due.where(filter=FieldFilter('capture_at', '>=', 0))
            .where(filter=FieldFilter('duration_seconds', '>', 0))
            .where(filter=FieldFilter('duration_seconds', '<=', MAX_CAPTURE_DURATION_SECONDS))
        )
        untrusted_measured = count(measured.where(filter=FieldFilter('capture_time_trust', '==', 'untrusted')))
        unmeasured = count(due) - count(measured) + untrusted_measured
        if unmeasured < 0:
            raise ValueError('inconsistent ready counts')
        # A valid capture starting before this bound cannot overlap the window,
        # even at the admission duration ceiling.
        candidates = (
            measured.where(filter=FieldFilter('capture_at', '>=', now - window - MAX_CAPTURE_DURATION_SECONDS))
            .order_by('capture_at')
            .order_by('duration_seconds')
            .order_by('available_at')
            .select(
                [
                    'state',
                    'merge_pending',
                    'compute_decision.outcome',
                    'available_at',
                    'capture_at',
                    'capture_time_trust',
                    'duration_seconds',
                ]
            )
        )
        docs = candidates.stream(transaction=transaction, retry=None, timeout=_remaining_timeout(deadline))
        return summarize((doc.to_dict() for doc in docs), now, window, unmeasured)

    return read(client.transaction(read_only=True, max_attempts=1))
