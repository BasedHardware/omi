"""Correlate sampled builder decisions with Cloud Tasks and the physical card. No content or database I/O."""

import hashlib
import json
import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from functools import wraps
from itertools import islice

from utils.conversations.v3 import metrics

logger = logging.getLogger(__name__)
_delivery = ContextVar('v3_card_delivery', default=None)
_started = ContextVar('v3_card_pass_started', default=None)
MAX_ROWS = 12


def tag(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(',', ':')).encode()).hexdigest()[:32]


def sampled(uid):
    return int(metrics.owner_tag(uid)[:2], 16) < 4


def wake_clock(uid, scheduled):
    return {'card_wake_ms': (time.time_ns() // 1_000_000, scheduled * 1000)} if sampled(uid) else {}


@contextmanager
def delivery(uid, headers, retry, wake):
    task = headers.get('x-cloudtasks-taskname')
    queue = headers.get('x-cloudtasks-queuename')
    # Sample owners so earlier passes and redeliveries stay in the same sample.
    selected = task and queue and sampled(uid)
    reset = _delivery.set((uid, tag(queue, task), retry, *(wake or (0, 0))) if selected else None)
    try:
        yield
    finally:
        _delivery.reset(reset)


def timed_pass(run):
    @wraps(run)
    async def wrapped(uid, *args, **kwargs):
        context = _delivery.get()
        if not context or context[0] != uid or kwargs.get('derive') or kwargs.get('on_open'):
            return await run(uid, *args, **kwargs)
        reset = _started.set(time.time_ns() // 1_000_000)
        try:
            return await run(uid, *args, **kwargs)
        finally:
            _started.reset(reset)

    return wrapped


def claim_tag(uid, row):
    spans = (
        (rid, span['start'].isoformat(), span['end'].isoformat())
        for rid, claims in (row.get('_v3_claims') or {}).items()
        for span in claims
    )
    # A partial fingerprint must never attribute another pass. Bound work on very fragmented recordings.
    sampled_spans = list(islice(spans, 65))
    return tag(uid, sorted(sampled_spans)) if 0 < len(sampled_spans) <= 64 else '-'


def record_batch(uid, rows, prior, attempts, *, written=None, skipped=()):
    """Without a committed write set this records an actual transaction replay, before it runs."""
    context = _delivery.get()
    started = _started.get()
    if started is None or not context or context[0] != uid:
        return

    def emit():
        reported = 0
        for row in rows:
            cid = row['id']
            if (
                (written is not None and cid not in written)
                or cid in skipped
                or row.get('deleted')
                or row.get('manual_end')
            ):
                continue
            previous = prior.get(cid)
            due = row.get('_v3_preview_due_at')
            finished = (
                row.get('status') in ('processing', 'completed')
                and not row.get('home_hidden')
                and not row.get('discarded')
                and row.get('kind') not in ('media', 'background')
            )
            if (
                previous
                and not isinstance(due, datetime)
                and (
                    not finished
                    or (previous.get('home_list_visible') and previous.get('status') in ('processing', 'completed'))
                )
                and attempts == 1
            ):
                continue
            decision = 'defer' if isinstance(due, datetime) else 'publish' if finished else 'other'
            if written is None:
                decision = 'retry'
            window = tag(
                round(row['started_at'].timestamp() * 1000),
                round(row['finished_at'].timestamp() * 1000),
                sorted(set(row.get('v3_recording_ids') or [])),
            )
            logger.info(
                'event=v3_card_pass card=%s window=%s claims=%s task=%s request_ms=%d due_ms=%d pass_ms=%d seen_ms=%d birth=%d listed=%d decision=%s next_ms=%d delivery_retry=%d txn_tries=%d',
                tag(uid, cid),
                window,
                claim_tag(uid, row),
                context[1],
                context[3],
                context[4],
                started,
                time.time_ns() // 1_000_000,
                previous is None and written is not None,
                finished and written is not None,
                decision,
                round(due.timestamp() * 1000) if isinstance(due, datetime) else 0,
                context[2],
                attempts,
            )
            reported += 1
            if reported == MAX_ROWS:
                break

    metrics.safe_metric(emit)
