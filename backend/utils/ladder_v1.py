"""Ladder usage display, feature access and daily API caps."""

from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from config import ladder_v1 as policy
from config.plan_catalog import ENTITLEMENT_VERSIONS
from utils.observability.fallback import record_fallback

_UNRESOLVED = object()


def account(uid: str, subscription: Any = _UNRESOLVED, *, firestore_client: Any = None):
    if subscription is _UNRESOLVED:
        from database import users as users_db

        kwargs = {'firestore_client': firestore_client} if firestore_client is not None else {'use_cache': True}
        subscription = users_db.get_user_valid_subscription(uid, provision=False, **kwargs)
    return policy.entitlements(subscription)


def usage_snapshot(
    uid: str, subscription: Any = _UNRESOLVED, *, firestore_client: Any = None, session_cache: Any = None
) -> dict | None:
    entitlement = account(uid, subscription, firestore_client=firestore_client)
    if entitlement is None:
        return None
    from database import usage_units

    now = datetime.now(timezone.utc)
    kwargs = {'session_cache': session_cache} if session_cache is not None else {}
    snapshot = usage_units.get_usage_units(
        uid, now, firestore_client=firestore_client, entitlements=entitlement, **kwargs
    )
    reset = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=timezone.utc)
    budget = snapshot['budget_units']
    if not budget or budget <= 0:
        raise ValueError('Invalid ladder usage budget')
    return dict(
        snapshot,
        budget_percent=100 * snapshot['used_units'] / budget,
        reset_at=int(reset.timestamp()),
        period_id=now.strftime('%Y-%m'),
        plan_id=entitlement['plan_id'],
    )


def feature_allowed(uid: str, feature: str, subscription: Any = _UNRESOLVED) -> bool | None:
    if not policy.enabled('LADDER_V1_PRO_GATES_ENABLED'):
        return None
    entitlement = account(uid, subscription)
    if entitlement is None:
        return None
    if policy.pro_trigger(feature):
        return entitlement['plan_id'] in ('operator', 'architect')
    return True


def api_max_reads_per_request(uid: str, subscription: Any = _UNRESOLVED) -> int | None:
    """Per-request list-read cap for a ladder account.

    ``None`` means the account is legacy, so callers keep today's shared
    ListReadBudget default. This is not wired into routes yet.
    """
    entitlement = account(uid, subscription)
    if entitlement is None:
        return None
    limits = ENTITLEMENT_VERSIONS['ladder_v1']['api_max_reads_per_request']
    return int(limits[entitlement['plan_id']])


def enforce_daily_cap(uid: str) -> dict | None:
    if not policy.mcp_daily_caps_enabled():
        return None
    entitlement = account(uid)
    if entitlement is None:
        return None
    cap = ENTITLEMENT_VERSIONS['ladder_v1']['mcp_daily_caps'][entitlement['plan_id']]
    try:
        from database.ladder_v1 import reserve_daily_request

        result = reserve_daily_request(uid, cap)
    except Exception:
        record_fallback(
            component='other',
            from_mode='ladder_daily_cap',
            to_mode='unavailable',
            reason='provider_error',
            outcome='degraded',
        )
        raise HTTPException(status_code=503, detail='usage_unavailable', headers={'Retry-After': '30'})
    plan_id = entitlement['plan_id']
    upgrade_plan = 'plus' if plan_id == 'basic' else 'operator' if plan_id == 'plus' else None
    if not result['allowed']:
        raise HTTPException(
            status_code=429,
            detail={'error': 'mcp_daily_cap', 'trigger': 'mcp_daily_cap', **result, 'upgrade_plan': upgrade_plan},
            headers={'Retry-After': str(max(1, result['reset_at'] - int(datetime.now(timezone.utc).timestamp())))},
        )
    # plan_id comes from the entitlement read above: callers reuse it rather than read again.
    return dict(result, plan_id=plan_id, upgrade_plan=upgrade_plan)
