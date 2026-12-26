"""Fail-closed policy helpers for the one-time self-heal pilot."""

from __future__ import annotations

import hashlib
import heapq
import math
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence
from uuid import uuid4

from google.cloud import firestore

from config.selfheal_pilot import PILOT_ID, PILOT_MAX_SPEND_USD, pilot_enabled
from database._client import get_data_plane_firestore_client
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from utils.conversations.lifecycle_clocks import recovery_clock as lifecycle_recovery_clock, utc
from utils.selfheal_pilot_accounting import reservation_exceeded, reservation_remaining_usd, valid_meter

PILOT_MAX_ROWS = 5_000
PILOT_MAX_SCAN = 1_500_000
PILOT_BATCH_SCAN = 2_000
PILOT_STATE_COLLECTION = 'selfheal_pilot_runs'
PILOT_COST_LIMIT_ENV = {
    'notes': 'SELFHEAL_PILOT_MAX_NOTES_USD_PER_ROW',
    'diarization': 'SELFHEAL_PILOT_MAX_DIARIZATION_USD_PER_ROW',
    'embedding': 'SELFHEAL_PILOT_MAX_EMBEDDING_USD_PER_ROW',
    'downstream': 'SELFHEAL_PILOT_MAX_DOWNSTREAM_USD_PER_ROW',
}
PILOT_REQUIRED_RATE_ENV = (
    'SELFHEAL_PILOT_DIARIZATION_USD_PER_AUDIO_MINUTE',
    'SELFHEAL_PILOT_EMBEDDING_USD_PER_CALL',
)
PILOT_REQUIRED_SWITCHES = {
    'LLM_GATEWAY_ACCOUNTING_ENABLED': frozenset({'1', 'true', 'yes'}),
    'OMI_LLM_GATEWAY_FEATURE_MODE': frozenset({'1', 'true', 'yes', 'gateway'}),
}


def enabled() -> bool:
    """Allow the pilot unless killed. Invalid explicit values stop admission."""
    return pilot_enabled()


def recovery_clock(uid: str, row: Mapping[str, Any], *, allow_fallback: bool = False) -> datetime | None:
    """Return the normal speech clock, with the pilot-only activity fallback."""
    return lifecycle_recovery_clock(uid, row, allow_pilot_fallback=allow_fallback)


def cost_ceiling_by_type(environ: Mapping[str, str] | None = None) -> dict[str, float] | None:
    """Read conservative per-row maximum liabilities for every paid call type.

    A partial or invalid quote is unavailable. In particular the notes target
    is not used as a ceiling, and zero cannot stand in for an unpriced service.
    """
    env = os.environ if environ is None else environ
    costs: dict[str, float] = {}
    for call_type, variable in PILOT_COST_LIMIT_ENV.items():
        raw = env.get(variable)
        if raw is None:
            return None
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value) or value <= 0:
            return None
        costs[call_type] = value
    for variable in PILOT_REQUIRED_RATE_ENV:
        raw = env.get(variable)
        try:
            value = float(raw) if raw is not None else float('nan')
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value) or value <= 0:
            return None
    for variable, accepted in PILOT_REQUIRED_SWITCHES.items():
        if str(env.get(variable, '')).strip().lower() not in accepted:
            return None
    return costs


def paid_call_rate(variable: str) -> float | None:
    try:
        value = float(os.getenv(variable, ''))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def cost_total(costs: Mapping[str, float] | None) -> float | None:
    if not costs or set(costs) != set(PILOT_COST_LIMIT_ENV):
        return None
    values = list(costs.values())
    if any(not math.isfinite(value) or value <= 0 for value in values):
        return None
    return sum(values)


def admission_stop_reason(
    *,
    admitted_count: int,
    spent_usd: float,
    reserved_usd: float,
    next_row_ceiling_usd: float | None,
    state_readable: bool = True,
) -> str | None:
    """Return why a row cannot be safely admitted, with spend checked first."""
    if not state_readable:
        return 'spend_meter_unreadable'
    values = (spent_usd, reserved_usd)
    if any(not math.isfinite(value) or value < 0 for value in values):
        return 'spend_meter_invalid'
    if next_row_ceiling_usd is None or not math.isfinite(next_row_ceiling_usd) or next_row_ceiling_usd <= 0:
        return 'spend_meter_unpriced'
    if spent_usd + reserved_usd + next_row_ceiling_usd > PILOT_MAX_SPEND_USD:
        return 'spend_cap'
    if admitted_count >= PILOT_MAX_ROWS:
        return 'row_cap'
    return None


def normalize_clock(value: object) -> datetime | None:
    """Normalize a candidate's persisted ordering clock for comparison."""
    parsed = utc(value)
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def retain_oldest_candidate(
    heap: list[tuple[float, str, int, dict[str, Any]]],
    candidate: dict[str, Any],
    *,
    limit: int,
    sequence: int,
) -> None:
    """Keep a bounded max-heap of the globally oldest candidates seen so far."""
    clock = normalize_clock(candidate.get('sort_clock'))
    if clock is None or limit <= 0:
        return
    stamp = clock.timestamp()
    item = (-stamp, str(candidate['path']), sequence, candidate)
    if len(heap) < limit:
        heapq.heappush(heap, item)
    elif stamp < -heap[0][0]:
        heapq.heapreplace(heap, item)


def ordered_candidates(heap: list[tuple[float, str, int, dict[str, Any]]]) -> list[dict[str, Any]]:
    return sorted((item[3] for item in heap), key=lambda row: (row['sort_clock'], row['path']))


def _client(firestore_client: Any = None) -> Any:
    return firestore_client or get_data_plane_firestore_client()


def _state_ref(client: Any) -> Any:
    return client.collection(PILOT_STATE_COLLECTION).document(PILOT_ID)


def row_id(path: str) -> str:
    return hashlib.sha256(path.encode('utf-8')).hexdigest()


def get_state(*, firestore_client: Any = None) -> dict[str, Any] | None:
    snapshot = _state_ref(_client(firestore_client)).get()
    if not getattr(snapshot, 'exists', False):
        return None
    value = snapshot.to_dict()
    return value if isinstance(value, dict) else None


def acquire_scan(*, now: datetime, firestore_client: Any = None) -> tuple[str, int] | None:
    """Take or renew an expired preparation lease before reading candidates."""
    client = _client(firestore_client)
    state_ref = _state_ref(client)
    owner = uuid4().hex

    @firestore.transactional
    def acquire(transaction: Any) -> tuple[str, int] | None:
        snapshot = state_ref.get(transaction=transaction)
        state = snapshot.to_dict() or {} if getattr(snapshot, 'exists', False) else {}
        if state.get('status') in {'prepared', 'complete', 'halted'}:
            return None
        lease_until = state.get('scan_lease_until')
        if isinstance(lease_until, datetime) and lease_until > now:
            return None
        generation = int(state.get('scan_generation') or 0) + 1
        transaction.set(
            state_ref,
            {
                'schema_version': 1,
                'status': 'preparing',
                'scan_generation': generation,
                'scan_owner': owner,
                'scan_lease_until': now + timedelta(minutes=10),
                'updated_at': now,
            },
            merge=True,
        )
        return owner, generation

    return acquire(client.transaction())


def renew_scan(owner: str, generation: int, *, now: datetime, firestore_client: Any = None) -> bool:
    client = _client(firestore_client)
    state_ref = _state_ref(client)

    @firestore.transactional
    def renew(transaction: Any) -> bool:
        snapshot = state_ref.get(transaction=transaction)
        state = snapshot.to_dict() or {} if getattr(snapshot, 'exists', False) else {}
        if state.get('status') != 'preparing' or state.get('scan_owner') != owner:
            return False
        if int(state.get('scan_generation') or 0) != generation:
            return False
        transaction.set(state_ref, {'scan_lease_until': now + timedelta(minutes=10), 'updated_at': now}, merge=True)
        return True

    return renew(client.transaction())


def write_prepared_cohort(
    owner: str,
    generation: int,
    candidates: Sequence[Mapping[str, Any]],
    *,
    boundary_clock: datetime | None,
    scanned: int,
    refusal_histogram: Mapping[str, int],
    now: datetime,
    firestore_client: Any = None,
) -> bool:
    """Persist the immutable selected cohort before marking it ready."""
    client = _client(firestore_client)
    state_ref = _state_ref(client)
    rows = state_ref.collection('rows')

    @firestore.transactional
    def stage(transaction: Any, chunk: Sequence[Mapping[str, Any]]) -> bool:
        # A concurrent wipe conflicts with this read, including after the scan.
        state = state_ref.get(transaction=transaction).to_dict() or {}
        if state.get('scan_owner') != owner or state.get('scan_generation') != generation:
            return False
        for uid in {candidate['uid'] for candidate in chunk}:
            marker = account_deletion_document(uid, firestore_client=client).get(transaction=transaction)
            if account_deletion_marker_blocks_access(
                marker_exists=marker.exists, raw_status=(marker.to_dict() or {}).get('wipe_status')
            ):
                return False
        for candidate in chunk:
            row_ref = rows.document(row_id(candidate['path']))
            transaction.set(
                row_ref,
                {
                    **dict(candidate),
                    'generation': generation,
                    'status': 'selected',
                    'cost_usd_by_type': {'notes': 0.0, 'diarization': 0.0, 'embedding': 0.0, 'downstream': 0.0},
                },
            )
        return True

    for start in range(0, len(candidates), 400):
        if not renew_scan(owner, generation, now=datetime.now(timezone.utc), firestore_client=client):
            return False
        if not stage(client.transaction(), candidates[start : start + 400]):
            return False

    @firestore.transactional
    def finish(transaction: Any) -> bool:
        snapshot = state_ref.get(transaction=transaction)
        state = snapshot.to_dict() or {} if getattr(snapshot, 'exists', False) else {}
        if state.get('status') != 'preparing' or state.get('scan_owner') != owner:
            return False
        if int(state.get('scan_generation') or 0) != generation:
            return False
        transaction.set(
            state_ref,
            {
                'status': 'prepared',
                'active_generation': generation,
                'cohort_boundary': {'clock': boundary_clock},
                'selected_count': len(candidates),
                'scanned_count': scanned,
                'refusal_histogram': dict(refusal_histogram),
                'admitted_count': 0,
                'healed_count': 0,
                'failed_count': 0,
                'spent_usd': 0.0,
                'reserved_usd': 0.0,
                'scan_owner': None,
                'scan_lease_until': None,
                'updated_at': now,
            },
            merge=True,
        )
        return True

    return finish(client.transaction())


def get_candidates(*, firestore_client: Any = None) -> list[dict[str, Any]]:
    client = _client(firestore_client)
    state = get_state(firestore_client=client)
    if not state or state.get('status') not in {'prepared', 'halted', 'complete'}:
        return []
    generation = state.get('active_generation')
    snapshots = _state_ref(client).collection('rows').where('generation', '==', generation).stream()
    rows = [snapshot.to_dict() or {} for snapshot in snapshots]
    return sorted(
        rows,
        key=lambda row: (
            normalize_clock(row.get('sort_clock')) or datetime.max.replace(tzinfo=timezone.utc),
            row.get('path', ''),
        ),
    )


def ramp_stop_reason(state: Mapping[str, Any]) -> str | None:
    """Increase concurrent reservations only after verified recoveries."""
    admitted = state.get('admitted_count')
    healed = state.get('healed_count')
    failed = state.get('failed_count')
    if type(admitted) is not int or type(healed) is not int or type(failed) is not int:
        return 'pilot_state_unavailable'
    if min(admitted, healed, failed) < 0:
        return 'pilot_state_unavailable'
    if failed:
        return 'pilot_recovery_failed'
    if healed > admitted:
        return 'pilot_state_unavailable'
    limit = 1 if healed == 0 else 5 if healed < 5 else 10
    return 'awaiting_verification' if admitted - healed >= limit else None


def try_reserve_admission(
    path: str,
    ceiling_by_type: Mapping[str, float] | None,
    *,
    now: datetime,
    firestore_client: Any = None,
) -> tuple[bool, str | None]:
    """Reserve one candidate's full worst-case liability atomically."""
    client = _client(firestore_client)
    state_ref = _state_ref(client)
    row_ref = state_ref.collection('rows').document(row_id(path))
    ceiling = cost_total(ceiling_by_type)
    if ceiling is None:
        return False, 'spend_meter_unpriced'
    result: dict[str, Any] = {'ok': False, 'reason': None}

    @firestore.transactional
    def reserve(transaction: Any) -> tuple[bool, str | None]:
        state_snapshot = state_ref.get(transaction=transaction)
        row_snapshot = row_ref.get(transaction=transaction)
        state = state_snapshot.to_dict() or {} if getattr(state_snapshot, 'exists', False) else {}
        row = row_snapshot.to_dict() or {} if getattr(row_snapshot, 'exists', False) else {}
        if not valid_meter(state):
            return False, 'spend_meter_unreadable'
        reason = admission_stop_reason(
            admitted_count=int(state.get('admitted_count') or 0),
            spent_usd=float(state['spent_usd']),
            reserved_usd=float(state['reserved_usd']),
            next_row_ceiling_usd=ceiling,
            state_readable=bool(getattr(state_snapshot, 'exists', False) and getattr(row_snapshot, 'exists', False)),
        )
        if reason:
            return False, reason
        if state.get('status') != 'prepared':
            return False, 'pilot_state_unavailable'
        if row.get('status') != 'selected':
            return False, 'candidate_unavailable'
        stop = ramp_stop_reason(state)
        if stop:
            return False, stop
        transaction.set(
            state_ref,
            {
                'admitted_count': int(state.get('admitted_count') or 0) + 1,
                'reserved_usd': float(state['reserved_usd']) + ceiling,
                'updated_at': now,
            },
            merge=True,
        )
        transaction.set(
            row_ref,
            {
                'status': 'admitting',
                'admitted_at': now,
                'reserved_cost_usd_by_type': dict(ceiling_by_type or {}),
                'reservation_usd': ceiling,
                'reservation_remaining_usd': ceiling,
            },
            merge=True,
        )
        return True, None

    ok, reason = reserve(client.transaction())
    result.update(ok=ok, reason=reason)
    return result['ok'], result['reason']


def confirm_admission(
    path: str,
    *,
    job_id: str,
    now: datetime,
    firestore_client: Any = None,
) -> None:
    client = _client(firestore_client)
    row_ref = _state_ref(client).collection('rows').document(row_id(path))

    @firestore.transactional
    def confirm(transaction: Any) -> None:
        row = row_ref.get(transaction=transaction).to_dict() or {}
        if row.get('status') == 'admitting':
            transaction.update(row_ref, {'status': 'admitted', 'job_id': job_id, 'updated_at': now})

    confirm(client.transaction())


def refuse_candidate(
    path: str,
    reason: str,
    *,
    now: datetime,
    firestore_client: Any = None,
) -> None:
    """Persist one eligibility refusal and its bounded reason count."""
    client = _client(firestore_client)
    state_ref = _state_ref(client)
    row_ref = state_ref.collection('rows').document(row_id(path))

    @firestore.transactional
    def refuse(transaction: Any) -> None:
        state_snapshot = state_ref.get(transaction=transaction)
        row_snapshot = row_ref.get(transaction=transaction)
        state = state_snapshot.to_dict() or {}
        row = row_snapshot.to_dict() or {}
        if row.get('status') != 'selected':
            return
        histogram = dict(state.get('refusal_histogram') or {})
        histogram[reason] = int(histogram.get(reason, 0)) + 1
        transaction.set(state_ref, {'refusal_histogram': histogram, 'updated_at': now}, merge=True)
        transaction.set(
            row_ref,
            {
                'status': 'refused',
                'refusal_reason': reason,
                'reservation_remaining_usd': 0.0,
                'updated_at': now,
            },
            merge=True,
        )

    refuse(client.transaction())


def settle_admission_refusal(
    path: str,
    reason: str,
    *,
    now: datetime,
    firestore_client: Any = None,
) -> None:
    """Release a reservation when the transactional admission rejected a row."""
    client = _client(firestore_client)
    state_ref = _state_ref(client)
    row_ref = state_ref.collection('rows').document(row_id(path))

    @firestore.transactional
    def settle(transaction: Any) -> None:
        state_snapshot = state_ref.get(transaction=transaction)
        row_snapshot = row_ref.get(transaction=transaction)
        state = state_snapshot.to_dict() or {}
        row = row_snapshot.to_dict() or {}
        if row.get('status') != 'admitting' or row.get('pending_gateway'):
            return
        if not valid_meter(state):
            raise RuntimeError('pilot spend meter unavailable')
        reservation = row.get('reservation_remaining_usd')
        if not isinstance(reservation, (int, float)) or not math.isfinite(reservation) or reservation < 0:
            reservation = reservation_remaining_usd(row)
        reservation_unknown = reservation is None
        histogram = dict(state.get('refusal_histogram') or {})
        histogram[reason] = int(histogram.get(reason, 0)) + 1
        transaction.set(
            state_ref,
            {
                'admitted_count': max(0, int(state.get('admitted_count') or 0) - 1),
                'reserved_usd': max(
                    0.0,
                    float(state['reserved_usd']) - (0.0 if reservation is None else float(reservation)),
                ),
                'refusal_histogram': histogram,
                **({'status': 'halted', 'halt_reason': 'pilot_reservation_unavailable'} if reservation_unknown else {}),
                'updated_at': now,
            },
            merge=True,
        )
        transaction.set(
            row_ref,
            {
                'status': 'refused',
                'refusal_reason': reason,
                **({'reservation_remaining_usd': 0.0} if not reservation_unknown else {}),
                'updated_at': now,
            },
            merge=True,
        )

    settle(client.transaction())


def record_result(
    path: str,
    *,
    outcome: str,
    home_visible_after: bool | None,
    now: datetime,
    firestore_client: Any = None,
) -> None:
    """Record the final Home-visible recovery outcome for one admitted row."""
    client = _client(firestore_client)
    state_ref = _state_ref(client)
    row_ref = state_ref.collection('rows').document(row_id(path))

    @firestore.transactional
    def settle(transaction: Any) -> None:
        state_snapshot = state_ref.get(transaction=transaction)
        row_snapshot = row_ref.get(transaction=transaction)
        state = state_snapshot.to_dict() or {}
        row = row_snapshot.to_dict() or {}
        prior = row.get('status')
        if prior in {'healed', 'failed'}:
            return
        if prior not in {'admitted', 'admitting'}:
            return
        if not valid_meter(state):
            raise RuntimeError('pilot spend meter unavailable')
        reservation = row.get('reservation_remaining_usd')
        if not isinstance(reservation, (int, float)) or not math.isfinite(reservation) or reservation < 0:
            reservation = reservation_remaining_usd(row)
        reservation_unknown = reservation is None
        # A terminal job can still have undelivered gateway events.
        defer_release = bool(row.get('pending_gateway'))
        transaction.set(
            state_ref,
            {
                'healed_count': int(state.get('healed_count') or 0) + int(outcome == 'healed'),
                'failed_count': int(state.get('failed_count') or 0) + int(outcome == 'failed'),
                'reserved_usd': max(
                    0.0,
                    float(state['reserved_usd'])
                    - (0.0 if defer_release or reservation is None else float(reservation)),
                ),
                **(
                    {'status': 'halted', 'halt_reason': 'row_cost_exceeded_reservation'}
                    if reservation_exceeded(row) is True
                    else {}
                ),
                **(
                    {'status': 'halted', 'halt_reason': 'pilot_reservation_unavailable'}
                    if reservation_unknown or reservation_exceeded(row) is None
                    else {}
                ),
                'updated_at': now,
            },
            merge=True,
        )
        transaction.set(
            row_ref,
            {
                'status': outcome,
                'home_visible_after': home_visible_after,
                **(
                    {'reservation_remaining_usd': reservation if defer_release else 0.0}
                    if not reservation_unknown
                    else {}
                ),
                'updated_at': now,
            },
            merge=True,
        )

    settle(client.transaction())
