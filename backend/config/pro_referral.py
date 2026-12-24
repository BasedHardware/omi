"""QA-only Pro month credits. No checkout, renewal, or commercial plan writes."""

import hmac
import os
import re
from typing import Any, Mapping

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


def binding(friend: str, inviter: str) -> str:
    """One-way, directional claim reference. Never put a peer's UID on the profile."""
    secret = os.environ['ENCRYPTION_SECRET'].encode()
    return hmac.digest(secret, f'{PROGRAM}/{friend}/{inviter}'.encode(), 'sha256').hex()


def commercial_access(subscription: dict[str, Any], now: int, settled_stripe_id: str | None = None) -> bool:
    # Stripe projects past_due and canceled alike to Basic. Only a matching
    # terminal snapshot from the normal subscription refresh disambiguates them.
    stripe_id = subscription.get('stripe_subscription_id')
    if stripe_id and stripe_id != settled_stripe_id:
        return True
    trial_end = subscription.get('trial_end')
    if isinstance(trial_end, (float, int)) and trial_end >= now:
        return True
    if subscription.get('status') in ('trialing', 'past_due', 'unpaid', 'incomplete', 'paused'):
        return True
    if subscription.get('plan', 'basic') in ('basic', 'free'):
        return False
    end = subscription.get('current_period_end')
    return not isinstance(end, (int, float)) or end >= now


def commercial_fallback(user: dict[str, Any]) -> dict[str, Any] | None:
    """Keep every promo out of a participant's commercial row, including refundable Shopify grants.

    Even after the owner leaves the QA pair, a referral promo itself grants access until expiry.
    Copying it into the commercial row would turn free time into payment history.
    """
    promo = user.get(PROMO_FIELD)
    if not isinstance(promo, Mapping) or promo.get('source') == PROGRAM:
        return None
    referral = user.get('referral')
    if isinstance(referral, Mapping) and referral.get('program') == PROGRAM:
        return None
    if any(field in user for field in (CREDIT, 'referral_pending', 'referral_rewards')):
        return None
    return dict(promo)


def pause_patch(
    user: dict[str, Any], subscription: dict[str, Any], now: int, payment_status: str | None = None
) -> dict[str, Any]:
    """Bank unused seconds in the same write that starts commercial access."""
    settled = (
        subscription.get('stripe_subscription_id') if payment_status in ('canceled', 'incomplete_expired') else None
    )
    return bank_promo(user, now) if commercial_access(subscription, now, settled) else {}


def bank_promo(user: dict[str, Any], now: int) -> dict[str, Any]:
    promo = user.get(PROMO_FIELD) or {}
    normalized = normalize_subscription_promo(promo)
    if not normalized or promo.get('source') != PROGRAM:
        return {}
    remaining = normalized['expires_at'] - max(now, normalized['granted_at'])
    if remaining <= 0:
        return {}
    credit: dict[str, Any] = dict(user.get(CREDIT) or {})
    credit['seconds'] = credit.get('seconds', 0) + remaining
    return {CREDIT: credit, PROMO_FIELD: {**promo, 'status': 'paused'}}


def credit_patch(
    user: dict[str, Any], now: int, role: str | None = None, *, settled_stripe_id: str | None = None
) -> tuple[dict[str, Any], list[str]]:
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
    stored = user.get('subscription') or {}
    if commercial_access(stored, now, settled_stripe_id) or (not own and normalized and normalized['expires_at'] > now):
        # Both Python and Go suppress a promo under an undated paid row.
        # Surface it for provider repair, then retry on every subscription read.
        if stored.get('plan', 'basic') not in ('basic', 'free') and stored.get('current_period_end') is None:
            credit['needs_period_repair'] = True
        else:
            credit.pop('needs_period_repair', None)
        return ({CREDIT: credit} if credit != user.get(CREDIT) else {}), []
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
