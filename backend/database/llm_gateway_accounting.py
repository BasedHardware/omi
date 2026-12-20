"""Durable LLM-gateway accounting ledger writes.

The gateway is the producer, but Firestore is the canonical backend-owned
ledger. Events are immutable and idempotent by provider-attempt ID so retries
or process restarts cannot double-count a billed attempt.

Every newly persisted attempt with a user uid also increments a fail-open
hashed per-user-day rollup (``llm_gateway_user_days``) so the finops daily pull
can read one document per user-day instead of paging every attempt document.

Attempts without a uid (internal Jev, embedding and translation calls) skip
the rollup. They all landed on one ``{date}_anonymous`` document, ~97k
increments a day on a single Firestore document. No budget reader can ask for
it (each needs a uid), and the finops pull derives the anonymous bucket from
the attempts themselves. ``LLM_GATEWAY_ANONYMOUS_ROLLUP_SKIP=off`` is the kill
switch that restores the write.

Every newly created attempt carries ``ledger_expires_at`` (write time + 30 days)
for a Firestore TTL policy on ``llm_gateway_attempts.ledger_expires_at``. The
field is not ``expires_at``: notes v2 claim documents in the same collection
already use ``expires_at`` as their claim deadline and must not be expired.
The ledger is an internal finance record: attributed spend survives in ``llm_gateway_user_days``
and the finops pulls read recent settled days. Rows written before this field
existed have no ``ledger_expires_at`` and are never expired by the policy
(forward only). ``LLM_GATEWAY_ATTEMPTS_TTL=off`` is the kill switch
that stops stamping new rows.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore
from prometheus_client import Counter

from database._client import get_data_plane_firestore_client, get_firestore_client
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.llm_usage import resolve_usage_plan_id
from database.usage_units import gateway_shadow
from config.selfheal_pilot import PILOT_ID, PILOT_MAX_SPEND_USD
from utils.selfheal_pilot_accounting import (
    gateway_call_type,
    gateway_event_key,
    reservation_exceeded,
    reservation_remaining_usd,
    valid_meter,
)

ATTEMPTS_COLLECTION = 'llm_gateway_attempts'
USER_DAYS_COLLECTION = 'llm_gateway_user_days'

_UNATTRIBUTED = 'unattributed'
_ANONYMOUS_UID_HASH = 'anonymous'
_PROVIDER_COST_FIELDS = {'openai': 'cost_openai', 'gemini': 'cost_gemini'}
_OTHER_PROVIDER_COST_FIELD = 'cost_other_provider'
ANONYMOUS_ROLLUP_SKIP_ENV = 'LLM_GATEWAY_ANONYMOUS_ROLLUP_SKIP'
ATTEMPTS_TTL_ENV = 'LLM_GATEWAY_ATTEMPTS_TTL'
ATTEMPTS_TTL_FIELD = 'ledger_expires_at'
ATTEMPTS_TTL = timedelta(days=30)
_OFF_VALUES = frozenset({'off', 'false', '0', 'no', 'disabled'})

USER_DAY_ROLLUPS_TOTAL = Counter(
    'llm_gateway_user_day_rollups_total',
    'Per-user-day rollup writes after a new attempt, by bounded outcome',
    ['outcome'],
)

DELETION_MARKER_READS_TOTAL = Counter(
    'llm_gateway_accounting_deletion_marker_reads_total',
    'Completed transactional account deletion marker reads for attributed gateway accounting',
)

logger = logging.getLogger(__name__)


def anonymous_rollup_skipped() -> bool:
    """On unless the kill switch is set to an off word."""
    return os.getenv(ANONYMOUS_ROLLUP_SKIP_ENV, '').strip().lower() not in _OFF_VALUES


def attempts_ttl_enabled() -> bool:
    """On unless the kill switch is set to an off word."""
    return os.getenv(ATTEMPTS_TTL_ENV, '').strip().lower() not in _OFF_VALUES


class GatewayAccountingAccountDeleted(Exception):
    """The customer-plane deletion marker refused an accounting write."""


def record_llm_gateway_attempt(
    event: Mapping[str, Any],
    *,
    firestore_client: Any | None = None,
    fence_account_deletion: bool = False,
) -> bool:
    """Create one immutable gateway attempt event.

    Returns ``True`` for a new event and ``False`` for an already-persisted
    attempt. No prompts, provider response bodies, or credentials are accepted
    in the event schema constructed by the gateway.
    """
    attempt_id = _required_string(event, 'attempt_id')
    raw_uid = event.get('user_uid')
    uid = raw_uid.strip() if isinstance(raw_uid, str) else ''
    fenced = (fence_account_deletion or event.get('selfheal_pilot_id') == PILOT_ID) and bool(uid)
    if fenced and ('/' in uid or '\\' in uid):
        raise ValueError('invalid attributed gateway accounting uid')
    client = firestore_client or (get_data_plane_firestore_client() if fenced else get_firestore_client())
    data = dict(event)
    data['attempt_id'] = attempt_id
    if data.get('estimated_cost_micro_usd') is not None:
        data['estimated_cost_micro_usd'] = _micro_usd(data['estimated_cost_micro_usd'])
    annotation, shadow = gateway_shadow(data)
    rate_card_version = annotation['rate_card_version']
    data[f'usage_units_{rate_card_version}'] = annotation
    data['subscription_tier'] = _subscription_tier(client, data.get('user_uid'))
    try:
        plan_id = resolve_usage_plan_id(data.get('user_uid', ''), firestore_client=client)
    except Exception:
        logger.warning('Failed to resolve usage plan for uid=%s', data.get('user_uid'))
        plan_id = None
    data['plan_id'] = plan_id
    data['plan_attribution_status'] = 'complete' if plan_id is not None else 'missing'
    payer = data.get('payer')
    if payer == 'byok':
        data['cost_attribution_status'] = 'excluded'
        data['cost_exclusion'] = 'byok_provider_cost'
    elif data.get('estimated_cost_micro_usd') is not None and data.get('cost_status') not in {'not_omi_cost'}:
        data['cost_attribution_status'] = 'complete'
    elif data.get('cost_status') == 'not_omi_cost':
        data['cost_attribution_status'] = 'excluded'
        data['cost_exclusion'] = 'provider_not_omi_cost'
    else:
        data['cost_attribution_status'] = 'missing'
    if attempts_ttl_enabled():
        data[ATTEMPTS_TTL_FIELD] = datetime.now(timezone.utc) + ATTEMPTS_TTL
    if fenced:
        # Keep the pilot conversation identifier only in the erasable manifest.
        ledger_data = dict(data)
        ledger_data.pop('selfheal_pilot_conversation_id', None)
        created = _record_fenced_attempt(client, uid, ledger_data, shadow)
        record_selfheal_pilot_cost(client, data)
        return created
    try:
        client.collection(ATTEMPTS_COLLECTION).document(attempt_id).create(data)
    except AlreadyExists:
        record_selfheal_pilot_cost(client, data)
        return False
    _record_user_day_rollup(client, data, shadow)
    record_selfheal_pilot_cost(client, data)
    return True


def record_selfheal_pilot_cost(client: Any, data: Mapping[str, Any]) -> None:
    pilot_id = data.get('selfheal_pilot_id')
    conversation_id = data.get('selfheal_pilot_conversation_id')
    uid = data.get('user_uid')
    if pilot_id != PILOT_ID or not isinstance(uid, str) or not uid or not isinstance(conversation_id, str):
        return
    if not conversation_id or '/' in conversation_id or '\\' in conversation_id:
        return
    path = f'users/{uid}/conversations/{conversation_id}'
    state_ref = client.collection('selfheal_pilot_runs').document(PILOT_ID)
    row_ref = state_ref.collection('rows').document(hashlib.sha256(path.encode('utf-8')).hexdigest())
    attempt_id = str(data.get('attempt_id') or '')
    key = gateway_event_key(attempt_id)
    event_ref = row_ref.collection('cost_events').document(key)
    raw_cost = data.get('estimated_cost_micro_usd')
    cost_micro = _micro_usd(raw_cost)
    priced = data.get('cost_status') == 'estimated' and type(raw_cost) is int and raw_cost >= 0
    call_type = gateway_call_type(str(data.get('feature') or ''))
    now = datetime.now(timezone.utc)

    @firestore.transactional
    def record(transaction: Any) -> None:
        state_snapshot = state_ref.get(transaction=transaction)
        row_snapshot = row_ref.get(transaction=transaction)
        event_snapshot = event_ref.get(transaction=transaction)
        state = state_snapshot.to_dict() or {} if getattr(state_snapshot, 'exists', False) else {}
        row = row_snapshot.to_dict() or {} if getattr(row_snapshot, 'exists', False) else {}
        if getattr(event_snapshot, 'exists', False):
            return
        pending = dict(row.get('pending_gateway', {}))
        hold = pending.pop(key, None)
        terminal = row.get('status') in {'healed', 'failed'}
        if (
            not priced
            or not valid_meter(state)
            or not hold
            or hold.get('call_type') != call_type
            or (not terminal and row.get('status') not in {'admitting', 'admitted'})
        ):
            transaction.set(
                state_ref,
                {'status': 'halted', 'halt_reason': 'gateway_cost_unpriced_or_unbound', 'updated_at': now},
                merge=True,
            )
            return
        costs = dict(row.get('cost_usd_by_type') or {})
        costs[call_type] = round(float(costs.get(call_type) or 0) + cost_micro / 1_000_000, 6)
        updated_row = {**row, 'cost_usd_by_type': costs}
        remaining_after = reservation_remaining_usd(updated_row)
        remaining_before = reservation_remaining_usd(row)
        exceeded = reservation_exceeded(updated_row)
        if remaining_after is None or remaining_before is None or exceeded is None:
            transaction.set(
                state_ref,
                {'status': 'halted', 'halt_reason': 'pilot_reservation_unavailable', 'updated_at': now},
                merge=True,
            )
            return
        spent = float(state['spent_usd']) + cost_micro / 1_000_000
        reserved = float(state['reserved_usd'])
        if terminal and not pending:
            remaining_after = 0.0
        next_reserved = max(0.0, reserved - (remaining_before - remaining_after))
        exceeded = exceeded or cost_micro > hold['micro']
        over_cap = spent + next_reserved > PILOT_MAX_SPEND_USD
        transaction.create(
            event_ref,
            {
                'call_type': call_type,
                'cost_micro_usd': cost_micro,
                'source': 'llm_gateway_attempts',
                'attempt_id': attempt_id,
                'created_at': now,
            },
        )
        # update replaces the pending map, including removal of the settled key.
        transaction.update(
            row_ref,
            {
                'pending_gateway': pending,
                'cost_usd_by_type': costs,
                'actual_cost_usd': sum(float(value or 0) for value in costs.values()),
                'reservation_remaining_usd': remaining_after,
            },
        )
        transaction.set(
            state_ref,
            {
                'spent_usd': spent,
                'reserved_usd': next_reserved,
                **({'status': 'halted', 'halt_reason': 'per_type_cost_over_reservation'} if exceeded else {}),
                **({'status': 'halted', 'halt_reason': 'observed_spend_over_cap'} if over_cap else {}),
                'updated_at': now,
            },
            merge=True,
        )

    record(client.transaction())


def halt_selfheal_pilot_cost_meter(event: Mapping[str, Any], reason: str, *, firestore_client: Any = None) -> None:
    """Stop further admissions when an attributed model charge cannot be recorded."""
    if event.get('selfheal_pilot_id') != PILOT_ID:
        return
    client = firestore_client or get_data_plane_firestore_client()
    client.collection('selfheal_pilot_runs').document(PILOT_ID).set(
        {
            'status': 'halted',
            'halt_reason': reason[:100],
            'updated_at': datetime.now(timezone.utc),
        },
        merge=True,
    )


@firestore.transactional
def _create_fenced_attempt(transaction, client, uid, data, rollup):
    marker = account_deletion_document(uid, firestore_client=client).get(['wipe_status'], transaction=transaction)
    DELETION_MARKER_READS_TOTAL.inc()
    if account_deletion_marker_blocks_access(
        marker_exists=marker.exists, raw_status=(marker.to_dict() or {}).get('wipe_status')
    ):
        raise GatewayAccountingAccountDeleted
    transaction.create(client.collection(ATTEMPTS_COLLECTION).document(data['attempt_id']), data)
    if rollup is not None:
        document_id, update = rollup
        transaction.set(client.collection(USER_DAYS_COLLECTION).document(document_id), update, merge=True)


def _record_fenced_attempt(client, uid, data, shadow) -> bool:
    rollup = user_day_update(data, shadow)
    try:
        _create_fenced_attempt(client.transaction(), client, uid, data, rollup)
    except AlreadyExists:
        return False
    if rollup is not None:
        USER_DAY_ROLLUPS_TOTAL.labels(outcome='written').inc()
    return True


def _subscription_tier(client: Any, uid: object) -> str:
    if not isinstance(uid, str) or not uid.strip():
        return 'unattributed'
    uid = uid.strip()
    if '/' in uid or '\\' in uid:
        return 'unattributed'
    try:
        snapshot = client.collection('users').document(uid).get(['subscription'])
        if not getattr(snapshot, 'exists', False):
            return 'basic'
        raw = snapshot.to_dict()
        if not isinstance(raw, Mapping):
            return 'unknown'
        subscription = raw.get('subscription')
        if not isinstance(subscription, Mapping):
            return 'basic'
        plan = subscription.get('plan')
        if not isinstance(plan, str) or not plan.strip():
            return 'basic'
        # `free` was migrated to the current internal basic-plan identifier.
        return 'basic' if plan.strip() == 'free' else plan.strip()
    except Exception:
        # A plan lookup must not discard a confirmed provider-usage event. The
        # event remains attributable by UID and is auditable as tier unknown.
        return 'unknown'


def _required_string(event: Mapping[str, Any], key: str) -> str:
    value = event.get(key)
    if not isinstance(value, str):
        raise ValueError(f'gateway accounting event requires {key}')
    cleaned = value.strip()
    if not cleaned or '/' in cleaned or '\\' in cleaned:
        raise ValueError(f'gateway accounting event requires valid non-empty {key}')
    return cleaned


def _record_user_day_rollup(client: Any, data: Mapping[str, Any], shadow: Mapping[str, Any]) -> None:
    """Increment the hashed per-user-day rollup for one newly stored attempt.

    Fail-open by contract: the immutable attempt document already carries the
    canonical record, so a rollup failure is logged and never propagates. The
    document id and fields hold only the finops ``sha256(uid)[:16]`` hash —
    never a raw Firebase uid — and the ``date`` field keeps the per-day pull on
    Firestore's automatic single-field index (no composite index required).
    """
    uid_hash: str | None = None
    try:
        rollup = user_day_update(data, shadow)
        if rollup is None:
            return
        document_id, update = rollup
        uid_hash = update['uid_hash']
        client.collection(USER_DAYS_COLLECTION).document(document_id).set(update, merge=True)
        USER_DAY_ROLLUPS_TOTAL.labels(outcome='written').inc()
    except Exception:
        USER_DAY_ROLLUPS_TOTAL.labels(outcome='failed').inc()
        # The attempt ledger write already succeeded; losing one rollup
        # increment is recoverable from the attempts collection itself.
        logger.exception('user-day rollup failed (date=%s uid_hash=%s)', data.get('date'), uid_hash)


def user_day_update(data: Mapping[str, Any], shadow: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    raw_date = data.get('date')
    if not isinstance(raw_date, str) or not raw_date.strip():
        logger.warning('user-day rollup skipped: accounting event without a date')
        return None
    date = raw_date.strip()
    if '/' in date or '\\' in date or '..' in date:
        logger.warning('user-day rollup skipped: invalid date format %r', raw_date)
        return None
    uid_hash = _hashed_uid(data.get('user_uid'))
    if uid_hash == _ANONYMOUS_UID_HASH and anonymous_rollup_skipped():
        USER_DAY_ROLLUPS_TOTAL.labels(outcome='skipped_anonymous').inc()
        return None
    cost = _micro_usd(data.get('estimated_cost_micro_usd'))
    update: dict[str, Any] = {
        'date': date,
        'uid_hash': uid_hash,
        'attempts': firestore.Increment(1),
        # Last-seen attribution: plain fields overwrite via set(..., merge=True).
        'app_platform': _platform(data.get('app_platform')),
        'subscription_tier': data.get('subscription_tier'),
        'plan_id': data.get('plan_id'),
    }
    if cost > 0:
        update['cost_micro_usd_sum'] = firestore.Increment(cost)
        update[_provider_cost_field(data.get('provider'))] = firestore.Increment(cost)
        update[f'fc_{_feature_class(data.get("feature"))}'] = firestore.Increment(cost)
    if data.get('cost_status') != 'estimated':
        update['attempts_unpriced'] = firestore.Increment(1)
    update.update(shadow)
    return f'{date}_{uid_hash}', update


def _hashed_uid(uid: object) -> str:
    """The finops ledger uid convention: sha256 prefix, or anonymous when absent."""
    if isinstance(uid, str) and uid.strip():
        return hashlib.sha256(uid.strip().encode()).hexdigest()[:16]
    return _ANONYMOUS_UID_HASH


def _micro_usd(value: object) -> int:
    """Clamp and convert cost to a non-negative integer micro-USD.

    Protects finops accounting ledgers from negative ledger decrements
    and coerces float/numeric costs safely while rejecting booleans,
    infinities, and NaN.
    """
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (int, float)):
        try:
            val_float = float(value)
            if not math.isfinite(val_float) or val_float <= 0:
                return 0
            return int(round(val_float))
        except (ValueError, OverflowError):
            return 0
    if isinstance(value, str):
        try:
            val_float = float(value.strip())
            if not math.isfinite(val_float) or val_float <= 0:
                return 0
            return int(round(val_float))
        except (ValueError, OverflowError):
            return 0
    return 0


def _platform(value: object) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else _UNATTRIBUTED


def _provider_cost_field(provider: object) -> str:
    cleaned = provider.strip().lower() if isinstance(provider, str) else ''
    return _PROVIDER_COST_FIELDS.get(cleaned, _OTHER_PROVIDER_COST_FIELD)


def _feature_class(feature: object) -> str:
    """Mirror the finops ledger puller's per-user feature bucketing."""
    if not isinstance(feature, str) or not feature.strip():
        return 'extraction'
    feature = feature.strip().lower()
    if feature.startswith('desktop_'):
        return 'desktop'
    if feature == 'proactive_notification':
        return 'proactive_notification'
    if feature.startswith('chat') or feature.startswith('persona'):
        return 'chat'
    if feature == 'translation':
        return 'translation'
    if 'embedding' in feature:
        return 'embeddings'
    return 'extraction'
