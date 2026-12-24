"""QA-only Pro month credits. No checkout, renewal, or commercial plan writes."""

import hmac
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


def restored_promo(subscription: dict[str, Any], promo: dict[str, Any]) -> bool:
    # Stripe and Play both copy promo_subscription_payload into subscription.
    # Require its exact period and absence of commercial identity.
    return (
        promo.get('source') == PROGRAM
        and promo.get('status') == 'active'
        and subscription.get('plan') == promo.get('plan')
        and subscription.get('current_period_start') == promo.get('granted_at')
        and subscription.get('current_period_end') == promo.get('expires_at')
        and not any(
            subscription.get(key)
            for key in ('provider', 'stripe_subscription_id', 'current_price_id', 'prepaid', 'trial_end')
        )
    )


def pause_patch(user: dict[str, Any], subscription: dict[str, Any], now: int) -> dict[str, Any]:
    """Bank unused seconds in the same write that starts commercial access."""
    promo = user.get(PROMO_FIELD) or {}
    if restored_promo(subscription, promo) or not commercial_access(subscription, now):
        return {}
    return bank_promo(user, now)


def bank_promo(user: dict[str, Any], now: int) -> dict[str, Any]:
    promo = user.get(PROMO_FIELD) or {}
    normalized = normalize_subscription_promo(promo)
    if not normalized or promo.get('source') != PROGRAM:
        return {}
    remaining = normalized['expires_at'] - now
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
    if (not restored_promo(stored, promo) and commercial_access(stored, now, settled_stripe_id)) or (
        not own and normalized and normalized['expires_at'] > now
    ):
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
