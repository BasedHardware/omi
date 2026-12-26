"""Offline #29245 control. No environment, remote flag or request can enroll a user.

Keep one mutable observation per ASGI request so copied executor contexts see the
same decision. Only bounded labels leave the process. No receipt history or IDs
are retained beyond the request.
"""

import math
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime

from prometheus_client import Counter, Histogram

from config import firestore_read_levers
from config.policy.batch import cohort_bucket

# Offline tests override this constant. Changing it requires a separate RELEASE_GO.
CONTROL_PERCENT = 0
UPLOAD = 'http:/v2/sync-local-files'
STATUS = 'http:/v2/sync-local-files/{job_id}'
LIST = 'http:/v1/conversations'
RECONCILE = 'http:/v1/conversations-v3/reconcile'
LEVERS = {
    UPLOAD: 'sync_upload_transaction_reads',
    STATUS: 'sync_status_transaction_reads',
    LIST: 'conversation_day_list_cursor',
    RECONCILE: 'conversation_reconcile_snapshot_reuse',
}

READS = Counter('omi_read_pair_reads_total', 'Billed-equivalent Python reads', ['arm', 'origin'])
REQUESTS = Counter(
    'omi_read_pair_requests_total', 'Python requests by response class', ['arm', 'origin', 'engine', 'response']
)
UPLOADS = Counter(
    'omi_read_pair_uploads_total', 'One v2 attempt, including retries', ['arm', 'lane', 'engine', 'outcome']
)
RESPONSES = Counter('omi_read_pair_responses_total', 'V2 response by final lane', ['arm', 'lane', 'response'])
RECOVERY = Counter('omi_read_pair_recovery_total', 'Journal vs recovery flag', ['arm', 'journal', 'comparison'])
ROWS = Counter('omi_read_pair_rows_total', 'Conversation rows per commit', ['arm', 'writer', 'source', 'outcome'])
PAGES = Counter('omi_read_pair_pages_total', 'Day-shaped list pages', ['arm', 'header', 'paging'])
TERMINALS = Counter('omi_read_pair_terminals_total', 'First observed durable terminal', ['arm', 'outcome', 'clock'])
LATENCY = Histogram(
    'omi_read_pair_terminal_seconds',
    'Admission to first durable terminal',
    ['arm', 'outcome'],
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 86400),
)


def assignment(uid):
    if not CONTROL_PERCENT or not isinstance(uid, str) or not uid.strip():
        return 'excluded'
    try:
        # Per-lever ramps, kills and the authority shadow invalidate the whole pair.
        if not 0 < CONTROL_PERCENT < 100 or any(
            firestore_read_levers.lever_percent(key) != 100 for key in LEVERS.values()
        ):
            return 'excluded'
        if firestore_read_levers.lever_percent('privacy_checks_shadow'):
            return 'excluded'
        bucket = cohort_bucket(uid, 'firestore_read_pair_v1', bits=64, formula='modulo')
        return 'control' if bucket < CONTROL_PERCENT else 'treatment'
    except Exception:
        return 'excluded'


@dataclass
class Observation:
    origin: Callable[[], str]
    method: str | None
    owner: str | None = None
    arm: str = 'excluded'
    closed: bool = False
    lane: str = 'unknown'
    engine: str = 'unknown'
    outcome: str = 'unresolved'
    cursor_used: bool = False
    response: str = 'failed'


_request: ContextVar[Observation | None] = ContextVar('firestore_read_pair', default=None)


def begin(origin, method):
    return _request.set(Observation(origin, method)) if CONTROL_PERCENT else None


def current():
    state = _request.get()
    if state is not None and not state.closed:
        return state
    return None


def bind(uid):
    state = current()
    if state is None or state.origin() not in LEVERS:
        return
    if state.owner is None:
        state.owner = uid
        state.arm = assignment(uid)
    elif uid != state.owner:
        state.arm = 'excluded'


def control(origin, uid=None):
    state = current()
    return bool(state and state.arm == 'control' and state.origin() == origin and (uid is None or state.owner == uid))


def _inc(metric, *labels, amount=1):
    try:
        metric.labels(*labels).inc(amount)
    except Exception:
        pass  # Like the origin probe, never change a serving result on a metric failure.


def read(origin, amount):
    if origin in LEVERS:
        state = current()
        _inc(READS, state.arm if state else 'excluded', origin, amount=amount)


def finish(token):
    if token is None:
        return
    state = _request.get()
    _request.reset(token)
    if state is None:
        return
    state.closed = True
    origin = state.origin()
    if origin in LEVERS:
        _inc(REQUESTS, state.arm, origin, state.engine, state.response)
    if origin == UPLOAD and state.method == 'POST':
        _inc(RESPONSES, state.arm, state.lane, state.response)
        outcome = state.outcome
        if outcome == 'unresolved' and state.response != 'failed':
            outcome = 'unproven'
        _inc(UPLOADS, state.arm, state.lane, state.engine, outcome)


def lane(value):
    state = current()
    if state and value in ('fresh', 'backfill'):
        state.lane = value


def receipt(engine, outcome):
    """Only post-commit evidence can supply a first receipt. Never sum overlapping signals."""
    state = current()
    if not state or state.method != 'POST' or state.origin() != UPLOAD:
        return
    if engine not in ('go', 'python') or outcome not in ('batch', 'wal', 'legacy', 'retry', 'follow_on', 'unresolved'):
        return
    if state.outcome == 'follow_on':
        return
    if state.outcome in ('batch', 'wal', 'legacy', 'conflict'):
        if outcome in ('batch', 'wal', 'legacy'):
            state.outcome = 'conflict'
        return
    state.engine, state.outcome = engine, outcome


def recovery(journal, recovered):
    state = current()
    if state:
        label = journal if journal in ('fresh', 'recovered', 'mixed') else 'unknown'
        result = (
            'missing'
            if label == 'unknown' or recovered not in ('0', '1')
            else ('match' if (label, recovered) in (('fresh', '0'), ('recovered', '1')) else 'mismatch')
        )
        _inc(RECOVERY, state.arm, label, result)


def page(opted_in, requested, offset):
    state = current()
    if state:
        paging = 'cursor' if state.cursor_used else 'fallback' if requested else 'offset' if offset else 'first'
        _inc(PAGES, state.arm, 'opt_in' if opted_in else 'absent', paging)


def rows(paths, caller, outcome, origin):
    if not paths or outcome not in ('changed', 'delete', 'unclassified', 'ambiguous'):
        return
    source = 'reconcile' if origin == RECONCILE else 'other'
    module = caller.partition(':')[0]
    writer = {
        'database.conversations_v3': 'v3',
        'database.conversations': 'conversation',
        'database.record_wal_handoff': 'wal',
        'database.batch_pipeline_projection': 'projection',
    }.get(module, 'other')
    for _, _, uid, _, _ in paths:
        _inc(ROWS, assignment(uid), writer, source, outcome)


def projection_terminals(uid, previous, result, end, *, completed_members=None):
    # A partial settles the merged ledger first. Its originals remain processing
    # until upgrade, so their individual states cannot identify that transition.
    if not CONTROL_PERCENT or previous.get('status') != 'processing':
        return
    outcome = 'partial' if result.get('outcome') == 'partial' else 'complete'
    if result.get('reason_code') in ('source_deleted', 'conversation_deleted'):
        outcome = 'deleted'
    originals = (previous,)
    manifest = previous.get('coalescing')
    if manifest is not None:
        # Full completion has validated intake clocks, even for older manifests.
        originals = completed_members if completed_members is not None else manifest.get('members', ())
    for original in originals:
        terminal(uid, original, outcome, end)


def terminal(uid, row, outcome, end):
    """After the winning commit only. A partial -> complete upgrade is not a second terminal."""
    if (
        not CONTROL_PERCENT
        or outcome not in ('complete', 'deleted', 'partial', 'wal')
        or row.get('status') in ('partial', 'completed')
    ):
        return
    arm = assignment(uid)
    try:
        start = row.get('accepted_at', row.get('created_at'))
        if isinstance(start, datetime):
            start = start.timestamp()
        if type(start) in (int, float) and 0 < start <= end and math.isfinite(end):
            LATENCY.labels(arm, outcome).observe(end - start)
            _inc(TERMINALS, arm, outcome, 'valid')
            return
    except Exception:
        pass
    _inc(TERMINALS, arm, outcome, 'missing')
