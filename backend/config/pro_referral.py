"""QA-only Pro month credits. No checkout, renewal, or commercial plan writes."""

import os
import re
from typing import Any

from config.plan_catalog import PlanType
from config.subscription_promo import PROMO_FIELD, normalize_subscription_promo

PROGRAM = 'omi_pro_month_v2'
DAYS = 30
MONTH = DAYS * 86400
UID = re.compile(r'[A-Za-z0-9:_-]{1,128}')
CREDIT = 'referral_credit'


def qa_pair() -> set[str]:
    pair = {value.strip() for value in os.getenv('PRO_REFERRAL_QA_UIDS', '').split(',')}
    return pair if len(pair) == 2 and all(UID.fullmatch(value) for value in pair) else set()


def enabled(uid: str) -> bool:
    return uid in qa_pair()


def commercial_access(subscription: dict[str, Any], now: int) -> bool:
    # A pending cancellation or a provider trial still owns the full period.
    trial_end = subscription.get('trial_end')
    if isinstance(trial_end, (float, int)) and trial_end >= now:
        return True
    if subscription.get('plan', 'basic') in ('basic', 'free'):
        return subscription.get('status') == 'trialing'
    end = subscription.get('current_period_end')
    return not isinstance(end, (int, float)) or end >= now


def pause_patch(user: dict[str, Any], subscription: dict[str, Any], now: int) -> dict[str, Any]:
    """Bank unused seconds in the same write that starts commercial access."""
    promo: dict[str, Any] = user.get(PROMO_FIELD) or {}
    normalized = normalize_subscription_promo(promo)
    if not normalized or promo.get('source') != PROGRAM or not commercial_access(subscription, now):
        return {}
    remaining = normalized['expires_at'] - now
    if remaining <= 0:
        return {}
    credit: dict[str, Any] = dict(user.get(CREDIT) or {})
    credit['seconds'] = credit.get('seconds', 0) + remaining
    return {CREDIT: credit, PROMO_FIELD: {**promo, 'status': 'paused'}}


def credit_patch(user: dict[str, Any], now: int, role: str | None = None) -> tuple[dict[str, Any], list[str]]:
    """Accrue a month once per earned role. Emit grants only when access actually starts."""
    credit: dict[str, Any] = dict(user.get(CREDIT) or {})
    if role:
        credit['seconds'] = credit.get('seconds', 0) + MONTH
        credit['pending'] = [*credit.get('pending', []), role]
    if not credit.get('seconds'):
        return {}, []
    promo: dict[str, Any] = user.get(PROMO_FIELD) or {}
    normalized = normalize_subscription_promo(promo)
    own = promo.get('source') == PROGRAM
    if commercial_access(user.get('subscription') or {}, now) or (
        not own and normalized and normalized['expires_at'] > now
    ):
        return ({CREDIT: credit} if role else {}), []
    active = own and normalized and normalized['expires_at'] > now
    start = promo['granted_at'] if active else now
    end = promo['expires_at'] if active else now
    return {
        CREDIT: {'seconds': 0, 'pending': []},
        PROMO_FIELD: {
            'source': PROGRAM,
            'plan': PlanType.unlimited_v2.value,
            'status': 'active',
            'granted_at': start,
            'expires_at': end + credit['seconds'],
        },
    }, credit.get('pending', [])
