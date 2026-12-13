"""What a free reader is offered after backing out of the yearly checkout (an A/B/C test).

The trial paywall offers "Not ready for a year? Try monthly free" to a reader who leaves the yearly
checkout without buying. The experiment replaces that one sheet, at that moment only, with one of three
equal arms that the server assigns:

- ``control``: the monthly plan with a 7-day free trial, the shipped sheet, unchanged.
- ``long_trial``: the yearly plan with a 30-day free trial.
- ``first_year_199``: the first year of Omi Pro at the new-owner price (``utils.new_owner_offer``),
  in this reader's own 7-day window.

Enrollment is the Omi flag store rule ``DECLINE_FLAG_KEY``: its rollout percentage is the share of eligible
readers enrolled, and an absent, inactive or 0% rule enrolls nobody. The arm is a separate hash of the
uid, so a rollout change never moves a reader between arms. Eligibility is checked before the arm, so
the three arms see the same readers: a free plan, never billed by Stripe or Google Play, still
trial-eligible, a build that buys through Stripe, the US$ price (the coupon is USD only), no new-owner
window from outside this test, and not enrolled, in either of its arms, in another paywall experiment
(``EXCLUSIVE_WITH`` plus any rule the payload names in ``exclusive_with``), so nobody is in two at once.

Money. ``control`` and ``long_trial`` ask checkout for nothing it does not already give a first-time
Stripe buyer (``routers.payment``: a 1-30 day trial, first-time only). ``first_year_199`` opens the
reader's own new-owner window while ``NEW_OWNER_OFFER_ENABLED`` stays false for everyone else; checkout
applies the coupon only while that window is open, and it closes on purchase or after 7 days.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Callable, Optional

from utils import new_owner_offer, omi_flags
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

DECLINE_FLAG_KEY = 'paywall-decline-offer'
# Salt for the arm hash, distinct from the rollout hash (``omi_flags`` buckets on ``DECLINE_FLAG_KEY``).
ARM_HASH_KEY = 'paywall-decline-offer-arm'

CONTROL = 'control'
LONG_TRIAL = 'long_trial'
FIRST_YEAR = 'first_year_199'
ARMS = (CONTROL, LONG_TRIAL, FIRST_YEAR)

# Other paywall experiments' Omi flag rules. A uid any of them enrolls (control included) is left out of
# this one; an absent or inactive rule enrolls nobody. The onboarding Superwall test splits its enrolled
# uids on the phone, so only its rule, not its arm, is visible here.
EXCLUSIVE_WITH = (omi_flags.SUPERWALL_PAYWALL_FLAG_KEY,)

LONG_TRIAL_DAYS = 30
# Written on the new-owner window this test opens, so it is told apart from a window opened elsewhere.
WINDOW_SOURCE = 'paywall_decline_offer'


@dataclass(frozen=True)
class Decision:
    """``arm`` is None when the reader is not in the test; ``reason`` then says why."""

    arm: Optional[str] = None
    reason: Optional[str] = None


def arm_for(uid: str) -> str:
    """One of ``ARMS``, a third each, from a hash of the uid alone."""
    index = int(omi_flags.rollout_hash(ARM_HASH_KEY, uid) * len(ARMS))
    return ARMS[min(index, len(ARMS) - 1)]


def exclusive_with(payload: Optional[str]) -> Optional[tuple[str, ...]]:
    """The other experiments' rule keys from the payload (``{"exclusive_with": [...]}``).

    Empty for no payload; None for a payload that cannot be read, which enrolls nobody.
    """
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


def decide(
    uid: str,
    *,
    resolve: Callable[[str, str], Optional[omi_flags.Resolved]],
    play_client: bool,
    reader: Callable[[], new_owner_offer.Reader],
    record: Callable[[], Optional[dict]],
    currency: Callable[[], str],
    platform: Optional[str] = None,
    superwall_layer: Callable[[str, Optional[str]], bool] = omi_flags.superwall_reserves,
) -> Decision:
    """Whether this reader is in the test and in which arm. Lookups are passed in and run only as needed."""
    rule = resolve(DECLINE_FLAG_KEY, uid)
    if rule is None or not rule.enabled:
        return Decision(reason='not_enrolled')
    others = exclusive_with(rule.payload)
    if others is None:
        record_fallback(
            component='feature_flags',
            from_mode='paywall_decline_offer',
            to_mode='disabled',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return Decision(reason='payload_invalid')
    for key in EXCLUSIVE_WITH + others:
        if key == omi_flags.SUPERWALL_PAYWALL_FLAG_KEY:
            # Superwall takes the reader only on the platforms its rule names: an Android reader under
            # an iOS-only rule stays in this test. A request without a platform is reserved everywhere.
            if superwall_layer(uid, platform):
                return Decision(reason='other_experiment')
            continue
        other = resolve(key, uid)
        if other is not None and other.enabled:
            return Decision(reason='other_experiment')
    if play_client:
        return Decision(reason='play')
    facts = reader()
    if not facts.plan_is_free:
        return Decision(reason='paid')
    if facts.stripe_customer or facts.play_history:
        return Decision(reason='billing_history')
    if not facts.trial_eligible:
        return Decision(reason='not_new')
    arm = arm_for(uid)
    if arm == FIRST_YEAR and (not new_owner_offer.coupon_id() or not new_owner_offer.price_id()):
        return Decision(reason='offer_unconfigured')
    window = record()
    if window is not None and window.get('source') != WINDOW_SOURCE:
        return Decision(reason='new_owner_window')
    if currency() != new_owner_offer.CURRENCY:
        return Decision(reason='currency')
    return Decision(arm=arm)
