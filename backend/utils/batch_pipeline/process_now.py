"""Owner-chosen release of allowance-held batch audio: "Process now" (SCA-6157).

``POST /v1/users/cloud-held-audio/process`` releases the caller's own
``allowance_held`` units for one conversation, newest first. State lives on the
owner's existing ``allowance_holds`` row, so one transaction per unit both
spends from the budget and releases the unit:

- Free owners (no funded allowance, not on a paid plan) get ``MONTHLY_FREE_SECONDS``
  of released audio per UTC month, counted here. Each released unit carries the
  ``MARKER`` field so ``admission.batch_admission`` funds it instead of parking it
  again. Nothing releases without a press.
- Everyone else keeps the ordinary allowance rules: the press releases within the
  allowance left, and admission still decides every unit (no marker).
- The press holds a short run lease and stores its answer under its
  ``Idempotency-Key``, so a retry replays instead of releasing or charging twice.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import math
import uuid
from typing import Any, Callable

from config.policy.kill_switches import kill_switch
from database.batch_pipeline_allowance_hold import OWNERS, STATE
from database import batch_pipeline_admission_view as view
from database.batch_pipeline_recovery_fence import RetainedCapture, check_record_retention
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from utils.batch_pipeline.scheduler import Scheduler

logger = logging.getLogger(__name__)

SWITCH = 'BATCH_ALLOWANCE_PROCESS_NOW_ENABLED'
MARKER = 'process_now'
STATE_FIELD = 'process_now'
MONTHLY_FREE_SECONDS = 300 * 60
MAX_UNITS = 50
RUN_LEASE_SECONDS = 60
RECEIPTS_KEPT = 8
READ_TIMEOUT_SECONDS = 5.0


def enabled() -> bool:
    """On unless off. Off stops new releases and the admission bypass for released units."""
    return kill_switch(SWITCH, log=False)


def _month(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m')


def funded_by_press(job: Any, now: float) -> bool:
    """A unit a free owner released this UTC month; admission funds it (never the paid or ordinary path)."""
    marker = job.get(MARKER) if isinstance(job, dict) else None
    return isinstance(marker, dict) and marker.get('month') == _month(now) and enabled()


@dataclass
class Outcome:
    status: int
    body: dict = field(default_factory=dict)


def _seconds(job: dict) -> int:
    value = job.get('duration_seconds')
    return max(0, math.ceil(value)) if isinstance(value, (int, float)) and math.isfinite(value) else 0


def _answer(released: list[int], left: list[int], remaining: int | None, truncated: bool) -> dict:
    return {
        'released_count': len(released),
        'released_seconds': sum(released),
        'left_count': len(left),
        'left_seconds': sum(left),
        'remaining_seconds': remaining,
        'truncated': truncated,
    }


def _funding(uid: str) -> tuple[str, int | None]:
    """``('ordinary', seconds left or None)`` for a paid owner, ``('free', None)`` for anyone else on the free plan.

    A free-plan owner always spends the press budget, even with plan minutes left, so one owner never
    releases more than ``MONTHLY_FREE_SECONDS`` of held audio a month. ``('exhausted', 0)`` and
    ``('unavailable', 0)`` release nothing.
    """
    from utils import funded_processing
    from utils.stt_cap_dispatch import funded_allowance

    allowance = funded_allowance(uid, lane='batch')
    if allowance.reason in {'allowance_unavailable', 'usage_invalid'}:
        return 'unavailable', 0
    if not funded_processing.paid_owner(uid):
        return 'free', None
    return ('ordinary', allowance.remaining_seconds) if allowance.managed else ('exhausted', 0)


def read_held(store, uid: str, conversation_id: str | None, *, limit: int, timeout: float) -> list[dict]:
    """The owner's held units: one conversation's (state filtered), or the owner's own in capture order."""
    if conversation_id is not None:
        return view.read_jobs(store, uid, [conversation_id], limit=limit, timeout=timeout, state=STATE)
    return view.read_held_units(store, privacy_owner_key(uid), limit=limit, timeout=timeout)


class _LostLease(Exception):
    pass


def process(
    store,
    uid: str,
    conversation_id: str | None,
    key: str,
    now: float,
    *,
    read_jobs: Callable[..., list[dict]] = read_held,
    funding: Callable[[str], tuple[str, int | None]] = _funding,
) -> Outcome:
    """One press. 200 released, 402 no minutes, 404 nothing held, 409 another press running, 503 retry."""
    from utils.batch_pipeline.allowance_hold import AllowanceHolds

    owner_key = privacy_owner_key(uid)
    month = _month(now)
    token = uuid.uuid4().hex

    def claim(tx):
        row = tx.get(OWNERS, owner_key)
        if not row:
            return 'nothing', None
        state = row.get(STATE_FIELD) or {}
        receipt = (state.get('receipts') or {}).get(key)
        if receipt is not None:
            return 'replay', receipt
        if (state.get('running') or {}).get('until', 0) > now:
            return 'busy', None
        if not row.get('held_count'):
            return 'nothing', None
        row[STATE_FIELD] = {**state, 'running': {'token': token, 'until': now + RUN_LEASE_SECONDS}}
        tx.put(OWNERS, owner_key, row)
        return 'go', state.get('seconds', 0) if state.get('month') == month else 0

    def finish(tx, receipt=None):
        row = tx.get(OWNERS, owner_key)
        state = row.get(STATE_FIELD) or {}
        if (state.get('running') or {}).get('token') != token:
            return
        state.pop('running')
        if receipt is not None:
            receipts = {**(state.get('receipts') or {}), key: receipt}
            state['receipts'] = dict(list(receipts.items())[-RECEIPTS_KEPT:])
        row[STATE_FIELD] = state
        tx.put(OWNERS, owner_key, row)

    verdict, extra = store.run(claim)
    if verdict == 'replay':
        return Outcome(200, extra)
    if verdict != 'go':
        return Outcome(409 if verdict == 'busy' else 404)

    released: list[int] = []
    left: list[int] = []
    try:
        mode, remaining = funding(uid)
        if mode == 'free':
            remaining = max(0, MONTHLY_FREE_SECONDS - extra)
        rows = read_jobs(store, uid, [conversation_id], limit=MAX_UNITS + 1, timeout=READ_TIMEOUT_SECONDS)
        # More than the bound: this press takes the first MAX_UNITS read (the query has no newest-first
        # index) and says truncated, so the owner can press again for the rest.
        truncated, rows = len(rows) > MAX_UNITS, rows[:MAX_UNITS]
        held = [row for row in rows if row.get('segment_id')]
        if conversation_id is not None:
            held.sort(key=lambda row: (row.get('capture_at', 0), row['segment_id']), reverse=True)
        # Newest first, stopping at the first unit that does not fit: an older unit never jumps a newer one.
        for row in held:
            seconds = _seconds(row)
            if left or mode not in {'free', 'ordinary'}:
                left.append(seconds)
                continue
            outcome = _release_one(
                store, row['segment_id'], uid, conversation_id, owner_key, token, now, mode, remaining
            )
            if outcome == 'lost':
                raise _LostLease
            if isinstance(outcome, int):
                released.append(outcome)
                remaining = None if remaining is None else max(0, remaining - outcome)
            elif outcome == 'out':
                left.append(seconds)
            elif outcome == 'revoked':
                AllowanceHolds(store, None)._revoke(row['segment_id'], now)
    except _LostLease:
        return Outcome(409)
    except Exception:
        # The lease expires on its own; a retry of the same key resumes.
        logger.warning('event=process_now outcome=retry', exc_info=True)
        try:
            store.run(finish)
        except Exception:
            pass  # The lease expires on its own.
        return Outcome(503)

    answer = _answer(released, left, remaining, truncated)
    store.run(lambda tx: finish(tx, answer if released else None))
    if released:
        return Outcome(200, answer)
    if mode == 'unavailable':
        return Outcome(503)
    return Outcome(402 if left else 404)


def _release_one(store, segment, uid, conversation_id, owner_key, token, now, mode, remaining):
    """Seconds released, or 'skip' (not held any more), 'out' (does not fit), 'revoked' or 'lost'."""
    month = _month(now)

    def release(tx):
        row = tx.get(OWNERS, owner_key)
        state = row.get(STATE_FIELD) or {}
        if (state.get('running') or {}).get('token') != token:
            return 'lost'
        job = tx.get('jobs', segment)
        if (
            job.get('state') != STATE
            or job.get('owner_key') != owner_key
            or job.get('owner_id') != uid
            or (conversation_id is not None and job.get('conversation_id') != conversation_id)
        ):
            return 'skip'
        sources = (job.get('conversation_id'), job.get('capture_source_conversation_id'))
        tx.check_privacy(uid, tuple(value for value in sources if value), job.get('privacy_generation'))
        try:
            check_record_retention(tx, job)
        except RetainedCapture:
            return 'retained'  # Stays held and uncharged.
        seconds = _seconds(job)
        if mode == 'free':
            used = state.get('seconds', 0) if state.get('month') == month else 0
            if used + seconds > MONTHLY_FREE_SECONDS:
                return 'out'
            state.update(month=month, seconds=used + seconds)
            job[MARKER] = {'month': month, 'at': now}
        elif remaining is not None and seconds > remaining:
            return 'out'
        row[STATE_FIELD] = state
        row['held_count'] = max(0, row.get('held_count', 0) - 1)
        row['active'] = row['held_count'] > 0
        Scheduler.release_allowance_in_transaction(tx, job, now)
        tx.put(OWNERS, owner_key, row)
        return seconds

    try:
        return store.run(release)
    except BatchPrivacyBlocked:
        return 'revoked'
