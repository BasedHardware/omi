"""Monthly to yearly switch: a three-arm price test (Nik, 2026-12-09).

The switch offer (``utils.yearly_switch``) is shown to eligible monthly payers in Plans & Billing and,
under ``mobile-yearly-switch-prompt``, on Home and in Settings. This test changes what an enrolled
monthly payer is offered, in all three places at once:

- ``control``: today's offer, Omi Pro yearly at the catalog price (the PostHog experiment's baseline).
- ``first_year_199``: the first year for US$199 (coupon ``COUPON_ID``, a one-time amount off the yearly
  invoice), then the catalog price. Only an app that can say so asks for it (``first_year_offer``);
  an older app gets the full-price offer.
- ``holdout``: no switch offer anywhere. The plan picker in Plans & Billing is unchanged.

Enrollment is the Omi flag store rule ``TEST_FLAG_KEY``: its rollout percentage is the share of monthly
payers enrolled, and an absent, inactive or 0% rule enrolls nobody (everyone keeps today's offer). The arm
is a separate hash of the uid, so a rollout change never moves anyone between arms. A payload
``{"exclusive_with": ["<rule>", ...]}`` leaves out anyone another listed rule enrolls.

Money. The coupon is applied only by ``POST /v1/payments/upgrade-subscription`` with ``switch_now`` and
``first_year_offer``, for a uid this rule puts in ``first_year_199``, after the coupon is checked to bring
the yearly price to exactly ``FIRST_YEAR_AMOUNT``. The charge is still the previewed amount at its
proration date (``utils.yearly_switch``). The coupon has no promotion code, so nobody can type it.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Optional

import stripe

from utils import omi_flags
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

TEST_FLAG_KEY = 'yearly-switch-price-test'
# Salt for the arm hash, distinct from the rollout hash (``omi_flags`` buckets on ``TEST_FLAG_KEY``).
ARM_HASH_KEY = 'yearly-switch-price-test-arm'

CONTROL = 'control'
FIRST_YEAR = 'first_year_199'
HOLDOUT = 'holdout'
ARMS = (CONTROL, FIRST_YEAR, HOLDOUT)

# Live Stripe coupon made for this test only, so its redemptions are told apart from the new-owner offer's.
COUPON_ID = 'omi-yearly-switch-first-year-199'
COUPON_CURRENCY = 'usd'
FIRST_YEAR_AMOUNT = 19900  # cents
# Subscription metadata naming the arm a switch was made under (``switch_metadata``).
ARM_METADATA_KEY = 'omi_yearly_switch_arm'


def arm_for(uid: str) -> str:
    """One of ``ARMS``, a third each, from a hash of the uid alone."""
    index = int(omi_flags.rollout_hash(ARM_HASH_KEY, uid) * len(ARMS))
    return ARMS[min(index, len(ARMS) - 1)]


def _exclusive_with(payload: Optional[str]) -> Optional[tuple[str, ...]]:
    """Rule keys from ``{"exclusive_with": [...]}``; empty for no payload, None for one that cannot be read."""
    if not payload:
        return ()
    try:
        value = json.loads(payload)
    except ValueError:
        value = None
    keys = value.get('exclusive_with', []) if isinstance(value, dict) else None
    if not isinstance(keys, list) or not all(isinstance(key, str) and key for key in keys):
        return None
    return tuple(keys)


def arm(uid: str, resolve: Callable[[str, str], Optional[omi_flags.Resolved]] = omi_flags.resolve) -> Optional[str]:
    """This uid's arm, or None when the test does not enroll it (today's offer). A closed test's rule
    names the winner in ``variant``, which every enrolled reader then gets."""
    rule = resolve(TEST_FLAG_KEY, uid)
    if rule is None or not rule.enabled:
        return None
    others = _exclusive_with(rule.payload)
    if others is None:
        record_fallback(
            component='feature_flags',
            from_mode='yearly_switch_price_test',
            to_mode='disabled',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return None
    for key in others:
        other = resolve(key, uid)
        if other is not None and other.enabled:
            return None
    return rule.variant if rule.variant in ARMS else arm_for(uid)


def _get(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def coupon_refusal(yearly_amount: Optional[int], coupon: Any = None) -> Optional[str]:
    """Why the coupon must not be applied to this yearly price; None when it brings it to exactly US$199.

    ``coupon`` defaults to Stripe's current copy. Never raises: an unreadable coupon refuses.
    """
    try:
        coupon = coupon if coupon is not None else stripe.Coupon.retrieve(COUPON_ID)
    except Exception as exc:  # noqa: BLE001 - an unreadable coupon is never applied
        logger.warning('yearly switch coupon lookup failed: %s', type(exc).__name__)
        return 'coupon_unavailable'
    if (
        _get(coupon, 'valid') is not True
        or _get(coupon, 'duration') != 'once'
        or _get(coupon, 'percent_off')
        or _get(coupon, 'currency') != COUPON_CURRENCY
        or not yearly_amount
        or _get(coupon, 'amount_off') != int(yearly_amount) - FIRST_YEAR_AMOUNT
    ):
        return 'coupon_mismatch'
    return None


def switch_metadata(sub: Any, arm_name: str, now: Optional[int] = None) -> dict[str, str]:
    """Subscription metadata written by the switch: the arm and how long the reader had paid monthly.

    The tenure split of who took the first-year price (long-tenure payers who would have stayed monthly)
    is read from these, without joining another store.
    """
    now = int(now if now is not None else time.time())
    paid_from = max(int(_get(sub, 'start_date') or 0), int(_get(sub, 'trial_end') or 0))
    days = max(0, (now - paid_from) // 86400) if paid_from else 0
    return {ARM_METADATA_KEY: arm_name, 'omi_monthly_paid_days': str(days)}
