"""Capture-clock queue sample for the worker's Firestore jobs collection."""

import math
import time
from dataclasses import dataclass
from typing import Iterable, cast

from google.api_core.exceptions import DeadlineExceeded
from google.cloud.firestore import FieldFilter

from config.batch_pipeline import live_window_seconds
from database.batch_pipeline_store import is_admissible_ready
from database.firestore_retry import FIRESTORE_NO_RETRY
from utils.batch_pipeline.contracts import MAX_CAPTURE_DURATION_SECONDS

QUERY_TIMEOUT_SECONDS = 10
# Three counts and a candidate scan share the original 40 s budget.
# A progressing scan can use time left over by the counts.
READ_DEADLINE_SECONDS = 4 * QUERY_TIMEOUT_SECONDS


def _remaining_timeout(deadline: float, *, reserve_seconds: float = 0.0) -> float:
    remaining = deadline - time.monotonic() - reserve_seconds
    if remaining <= 0:
        raise TimeoutError('live-ready read deadline exceeded')
    return min(QUERY_TIMEOUT_SECONDS, remaining)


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

    def count(query):
        timeout = _remaining_timeout(deadline, reserve_seconds=QUERY_TIMEOUT_SECONDS)
        value = query.count().get(retry=FIRESTORE_NO_RETRY, timeout=timeout)[0][0].value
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
    due_count = count(due)
    measured_count = count(measured)
    # These independent metric reads may observe queue transitions between
    # queries. Keep the estimate within the sampled due total instead of
    # turning a transient count race into a failed sample.
    unmeasured = min(due_count, max(0, due_count - measured_count + untrusted_measured))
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

    def candidate_rows() -> Iterable[dict]:
        # The SDK consults retry._predicate even on a mid-stream timeout.
        # Disable automatic retries and resume only after making progress.
        query = candidates
        for attempt in range(4):
            last = None
            try:
                for doc in query.stream(retry=FIRESTORE_NO_RETRY, timeout=_remaining_timeout(deadline)):
                    last = doc
                    yield doc.to_dict()
                return
            except DeadlineExceeded:
                if last is None or attempt == 3:
                    raise
                # A snapshot cursor includes the document ID for equal sort keys.
                query = candidates.start_after(last)

    return summarize(candidate_rows(), now, window, unmeasured)
