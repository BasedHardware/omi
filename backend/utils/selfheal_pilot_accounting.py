"""Row-scoped, idempotent accounting for paid calls made during pilot healing."""

from __future__ import annotations

import hashlib
import math
import os
from contextvars import ContextVar
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Mapping
from uuid import uuid4

from google.cloud import firestore

from database._client import get_firestore_client
from config.selfheal_pilot import PILOT_CONVERSATION_HEADER, PILOT_ID_HEADER

PILOT_STATE_COLLECTION = 'selfheal_pilot_runs'
PILOT_CALL_TYPES = frozenset({'notes', 'diarization', 'embedding', 'downstream'})
_CURRENT_ROW: ContextVar[tuple[str, str, str] | None] = ContextVar('selfheal_pilot_cost_row', default=None)


def reservation_remaining_by_type(row: Mapping[str, Any]) -> dict[str, float] | None:
    """Compute unused per-type liability from an admitted row's observed costs."""
    reserved = row.get('reserved_cost_usd_by_type')
    costs = row.get('cost_usd_by_type')
    if not isinstance(reserved, dict) or not isinstance(costs, dict):
        return None
    if not PILOT_CALL_TYPES.issubset(reserved):
        return None
    remaining: dict[str, float] = {}
    for call_type in PILOT_CALL_TYPES:
        ceiling = reserved.get(call_type)
        actual = costs.get(call_type, 0.0)
        if not isinstance(ceiling, (int, float)) or not math.isfinite(ceiling) or ceiling <= 0:
            return None
        if not isinstance(actual, (int, float)) or not math.isfinite(actual) or actual < 0:
            return None
        remaining[call_type] = max(0.0, float(ceiling) - float(actual))
    return remaining


def reservation_remaining_usd(row: Mapping[str, Any]) -> float | None:
    remaining = reservation_remaining_by_type(row)
    return sum(remaining.values()) if remaining is not None else None


def reservation_exceeded(row: Mapping[str, Any]) -> bool | None:
    """Report whether any paid-call type exceeded its reserved maximum."""
    reserved = row.get('reserved_cost_usd_by_type')
    costs = row.get('cost_usd_by_type')
    if not isinstance(reserved, dict) or not isinstance(costs, dict):
        return None
    if not PILOT_CALL_TYPES.issubset(reserved):
        return None
    for call_type in PILOT_CALL_TYPES:
        ceiling = reserved.get(call_type)
        actual = costs.get(call_type, 0.0)
        if not isinstance(ceiling, (int, float)) or not math.isfinite(ceiling) or ceiling <= 0:
            return None
        if not isinstance(actual, (int, float)) or not math.isfinite(actual) or actual < 0:
            return None
        if float(actual) > float(ceiling):
            return True
    return False


@contextmanager
def cost_row_scope(pilot_id: str | None, uid: str, conversation_id: str) -> Iterator[None]:
    """Bind paid-call instrumentation to one admitted finalization row."""
    token = _CURRENT_ROW.set((pilot_id, uid, conversation_id) if pilot_id else None)
    try:
        yield
    finally:
        _CURRENT_ROW.reset(token)


def cost_row_active() -> bool:
    return _CURRENT_ROW.get() is not None


def gateway_pilot_headers() -> dict[str, str]:
    context = _CURRENT_ROW.get()
    if context is None:
        return {}
    pilot_id, _uid, conversation_id = context
    return {
        PILOT_ID_HEADER: pilot_id,
        PILOT_CONVERSATION_HEADER: conversation_id,
    }


def configured_rate(variable: str) -> float | None:
    try:
        value = float(os.getenv(variable, ''))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def record_paid_call_cost(
    call_type: str,
    cost_usd: float,
    *,
    attempt_id: str | None = None,
    firestore_client: Any = None,
) -> bool:
    """Persist one observed charge. A write failure propagates to the worker."""
    context = _CURRENT_ROW.get()
    if context is None:
        return False
    pilot_id, uid, conversation_id = context
    if call_type not in PILOT_CALL_TYPES:
        raise ValueError('unknown self-heal pilot paid-call type')
    if not math.isfinite(cost_usd) or cost_usd < 0:
        raise ValueError('invalid self-heal pilot call cost')
    client = firestore_client or get_firestore_client()
    state_ref = client.collection(PILOT_STATE_COLLECTION).document(pilot_id)
    path = f'users/{uid}/conversations/{conversation_id}'
    row_ref = state_ref.collection('rows').document(hashlib.sha256(path.encode('utf-8')).hexdigest())
    event_ref = row_ref.collection('cost_events').document(attempt_id or uuid4().hex)
    micro_usd = int(round(cost_usd * 1_000_000))

    @firestore.transactional
    def record(transaction: Any) -> bool:
        state_snapshot = state_ref.get(transaction=transaction)
        row_snapshot = row_ref.get(transaction=transaction)
        event_snapshot = event_ref.get(transaction=transaction)
        state = state_snapshot.to_dict() or {} if getattr(state_snapshot, 'exists', False) else {}
        row = row_snapshot.to_dict() or {} if getattr(row_snapshot, 'exists', False) else {}
        if getattr(event_snapshot, 'exists', False):
            return False
        if row.get('status') not in {'admitting', 'admitted'}:
            raise RuntimeError('self-heal pilot cost row is not admitted')
        costs = dict(row.get('cost_usd_by_type') or {})
        costs[call_type] = round(float(costs.get(call_type) or 0) + micro_usd / 1_000_000, 6)
        updated_row = {**row, 'cost_usd_by_type': costs}
        remaining_after = reservation_remaining_usd(updated_row)
        remaining_before = reservation_remaining_usd(row)
        exceeded = reservation_exceeded(updated_row)
        total = float(state.get('spent_usd') or 0) + micro_usd / 1_000_000
        reserved = float(state.get('reserved_usd') or 0)
        if remaining_after is None or remaining_before is None or exceeded is None:
            raise RuntimeError('self-heal pilot reservation is unavailable')
        next_reserved = max(0.0, reserved - (remaining_before - remaining_after))
        over_cap = total + next_reserved > 100.0
        updated_at = datetime.now(timezone.utc)
        transaction.create(
            event_ref,
            {'call_type': call_type, 'cost_micro_usd': micro_usd, 'created_at': updated_at},
        )
        transaction.set(
            row_ref,
            {
                'cost_usd_by_type': costs,
                'actual_cost_usd': sum(float(value or 0) for value in costs.values()),
                'reservation_remaining_usd': remaining_after,
            },
            merge=True,
        )
        transaction.set(
            state_ref,
            {
                'spent_usd': total,
                'reserved_usd': next_reserved,
                **({'status': 'halted', 'halt_reason': 'per_type_cost_over_reservation'} if exceeded else {}),
                **({'status': 'halted', 'halt_reason': 'observed_spend_over_cap'} if over_cap else {}),
                'updated_at': updated_at,
            },
            merge=True,
        )
        return True

    return record(client.transaction())
