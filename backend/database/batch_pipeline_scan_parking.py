"""Scan parking (``BATCH_SCAN_PARKING``): keep unchanged blocked, held or incomplete rows out of hot pages.

The serving finish page and the follow-up discovery page already filter and order on a per-row
discovery clock (``projection_finish_due_at`` and ``projection_followup_due_at``). Parking moves that
clock to ``parked_until`` after an attempt that changed nothing, so the page query skips the row and
pays no read for it until the clock is due again. Parking adds no query and no index.

Fences and bounds:

- ``parked_until`` records the clock value parking set, and ``parked_step`` counts consecutive parks.
  A row is parked only while its clock still equals ``parked_until``. A state move
  (``projection_finish_state_fields``), a hold release, the outbox or a dependency event
  (``unpark``) resets the clock to now. That unparks the row, and the next park starts again at
  ``BASE_SECONDS``.
- The delay doubles per unchanged park from ``BASE_SECONDS`` up to ``MAX_SECONDS`` (3600 s). A lost
  wake therefore costs at most one timer.
- Each park write is fenced on the exact result preimage the attempt validated. A concurrent receipt,
  state or wake write wins, and the row stays due.
- Recovery, erasure and targeted wakes read rows by id or through other indexes. They never read
  these clocks, so parking never hides a row from them.
- ``off`` restores today's pages. Rows that are already parked keep their future clocks and return
  within ``MAX_SECONDS``. They need no migration.
"""

from __future__ import annotations

import math
from typing import Iterable

from google.cloud import firestore
from prometheus_client import Counter

from database.batch_pipeline_projection_finish import (
    PROJECTION_FINISH_ASYNC_CLOCK,
    PROJECTION_FINISH_DUE_FIELD,
    PROJECTION_FINISH_STATES,
)
from database.batch_pipeline_projection_followup_clock import DUE_FIELD as FOLLOWUP_DUE_FIELD
from database.batch_pipeline_projection_followup_clock import STATES as FOLLOWUP_STATES
from database.batch_pipeline_shadow_hook import mirror_refresh

PARKED_UNTIL_FIELD = 'parked_until'
PARKED_STEP_FIELD = 'parked_step'
BASE_SECONDS = 60.0
MAX_SECONDS = 3600.0
# Dependency events name a content's units; a binding never needs more ids than this.
MAX_UNPARK_IDS = 33

PARKING_EVENTS = Counter(
    'omi_batch_pipeline_scan_parking_total',
    'BATCH_SCAN_PARKING writes and skips: rows parked off a hot page, unparked by an event, or left due',
    ['page', 'outcome'],
)
for _page, _outcome in (
    ('finish', 'parked'),
    ('finish', 'unchanged'),
    ('finish', 'error'),
    ('followup', 'parked'),
    ('followup', 'unchanged'),
    ('event', 'unparked'),
    ('event', 'error'),
):
    PARKING_EVENTS.labels(_page, _outcome)


def count(page: str, outcome: str, amount: int = 1) -> None:
    if amount > 0:
        PARKING_EVENTS.labels(page, outcome).inc(amount)


def _clock(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def park_delay(step: int) -> float:
    """Seconds a row parks on its ``step``-th consecutive unchanged park (0-based), capped."""
    step = max(0, min(int(step), 16))
    return min(BASE_SECONDS * (2**step), MAX_SECONDS)


def parked_step(row: dict, clock_field: str) -> int:
    """Consecutive parks still in force: 0 once anything moved the clock off ``parked_until``."""
    parked = _clock(row.get(PARKED_UNTIL_FIELD))
    clock = _clock(row.get(clock_field))
    step = row.get(PARKED_STEP_FIELD)
    if parked is None or clock is None or clock != parked or not isinstance(step, int) or isinstance(step, bool):
        return 0
    return max(0, step)


def is_parked(row: dict, clock_field: str, now: float) -> bool:
    parked = _clock(row.get(PARKED_UNTIL_FIELD))
    return parked is not None and parked > now and _clock(row.get(clock_field)) == parked


def park_fields(row: dict, clock_field: str, now: float, *, floor: float = 0.0) -> dict:
    """The clock and park fields for one more unchanged park of ``row``, at least ``floor`` seconds."""
    step = parked_step(row, clock_field)
    until = now + max(park_delay(step), min(max(0.0, floor), MAX_SECONDS))
    return {clock_field: until, PARKED_UNTIL_FIELD: until, PARKED_STEP_FIELD: step + 1}


def park_finish(store, segment: str, expected: dict, now: float) -> bool:
    """Park a synchronous finish-page row whose attempt was blocked or waiting and wrote nothing.

    ``expected`` is the result snapshot the attempt read. The write applies only when that snapshot
    is still exact, the row is still in a finish state, and its clock is a real (non-async) due clock
    that has already passed. Returns True when the row was parked.
    """
    if not math.isfinite(now):
        return False
    ref = store.ref('results', segment)

    @firestore.transactional
    def commit(transaction):
        row = ref.get(transaction=transaction).to_dict() or {}
        due = _clock(row.get(PROJECTION_FINISH_DUE_FIELD))
        if row != expected or row.get('projection_state') not in PROJECTION_FINISH_STATES:
            return False
        if due is None or due == PROJECTION_FINISH_ASYNC_CLOCK or due < 0 or due > now:
            return False
        transaction.update(ref, park_fields(row, PROJECTION_FINISH_DUE_FIELD, now))
        return True

    changed = commit(store.client.transaction())
    if changed:
        mirror_refresh(store.store.namespace, [('results', segment)])
    return changed


def park_followup(store, segment: str, expected: dict, now: float, floor: float) -> bool:
    """Park an async follow-up row whose validated attempt ended incomplete with no write.

    The same preimage fence as ``defer_unchanged``. The first park waits at least ``floor`` (today's
    bounded defer), and repeated unchanged parks double up to ``MAX_SECONDS``.
    """
    if not math.isfinite(now) or not math.isfinite(floor) or floor <= 0:
        return False
    ref = store.ref('results', segment)

    @firestore.transactional
    def commit(transaction):
        row = ref.get(transaction=transaction).to_dict() or {}
        due = _clock(row.get(FOLLOWUP_DUE_FIELD))
        if row != expected or row.get('projection_state') not in FOLLOWUP_STATES:
            return False
        # Missing clocks stay with the separately admitted backfill; a future clock is not ours to slide.
        if due is None or due > now:
            return False
        transaction.update(ref, park_fields(row, FOLLOWUP_DUE_FIELD, now, floor=floor))
        return True

    changed = commit(store.client.transaction())
    if changed:
        mirror_refresh(store.store.namespace, [('results', segment)])
    return changed


def unpark(store, segment_ids: Iterable[str], now: float) -> int:
    """A dependency event: return each parked row's clocks to ``now``. Returns the rows changed.

    One transactional read per id. A row is written only while it is still parked, so an event for
    rows that were never parked writes nothing. Owner, receipt and state fields are not touched.
    """
    if not math.isfinite(now):
        return 0
    changed: list[tuple[str, str]] = []
    for segment in list(dict.fromkeys(sid for sid in segment_ids if sid))[:MAX_UNPARK_IDS]:
        ref = store.ref('results', segment)

        @firestore.transactional
        def commit(transaction, ref=ref):
            row = ref.get(transaction=transaction).to_dict() or {}
            fields = {}
            state = row.get('projection_state')
            if state in FOLLOWUP_STATES and is_parked(row, FOLLOWUP_DUE_FIELD, now):
                fields[FOLLOWUP_DUE_FIELD] = now
            if state in PROJECTION_FINISH_STATES and is_parked(row, PROJECTION_FINISH_DUE_FIELD, now):
                fields[PROJECTION_FINISH_DUE_FIELD] = now
            if not fields:
                return False
            fields[PARKED_UNTIL_FIELD] = firestore.DELETE_FIELD
            fields[PARKED_STEP_FIELD] = firestore.DELETE_FIELD
            transaction.update(ref, fields)
            return True

        if commit(store.client.transaction()):
            changed.append(('results', segment))
    if changed:
        mirror_refresh(store.store.namespace, changed)
    return len(changed)
