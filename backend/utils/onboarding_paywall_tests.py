"""Two onboarding paywall experiments, assigned here and nowhere else.

Test 1, ``TRIAL_TERMS_KEY`` (which plans carry the 7-day free trial):

- ``control``: both plans, as shipped.
- ``yearly_only``: yearly keeps the trial; monthly is sold without free days, charged at start.

Test 3, ``PLACEMENT_KEY`` (where onboarding offers the trial paywall):

- ``signup``: right after sign-up and consent, as shipped.
- ``after_connect``: when the reader leaves the Connect step, paired or not.
- ``both``: at sign-up, and again after Connect for a reader who did not start a trial there.

Each test's enrollment is its Omi flag store rule: the rollout percentage is the share of eligible
readers enrolled, and an absent, inactive or 0% rule enrolls nobody. The arm is a separate hash of the
uid per test (``*_ARM_SALT``), so the two tests split the same traffic independently and a rollout
change never moves a reader between arms.

A reader is assigned once, by ``assign`` (``POST /v1/payments/onboarding-paywall-tests``, asked only by
app builds that can show every arm), and the arm is stored on the user document. Later reads return
the stored arm while the rule still enrolls the reader; switching the rule off puts everyone back on
the shipped paywall. Builds that never ask are never assigned, so checkout never refuses them.

First assignment requires a free account that is still trial-eligible and has no Stripe or Google
Play billing history. Both new and stored arms apply only on Stripe builds where Superwall does
not reserve the reader's platform. With no platform header, the account-wide reservation applies.
Test 1 also steps aside for the decline-moment test (``paywall-decline-offer``), whose control
offers the monthly free trial.

Checkout and changes to a running trial both enforce the stored ``yearly_only`` arm on non-yearly
prices while its rule enrolls the reader and neither higher-priority experiment takes precedence.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from config.plan_catalog import RECOGNIZED_STRIPE_PRICE_INTERVALS, configured_ladder_prices
from utils import new_owner_offer, omi_flags
from utils.subscription import get_paid_plan_definitions

logger = logging.getLogger(__name__)

TRIAL_TERMS_KEY = 'paywall-trial-yearly-only'
TRIAL_TERMS_ARM_SALT = 'paywall-trial-yearly-only-arm'
TRIAL_CONTROL = 'control'
YEARLY_ONLY = 'yearly_only'
TRIAL_TERMS_ARMS = (TRIAL_CONTROL, YEARLY_ONLY)

PLACEMENT_KEY = 'onboarding-trial-paywall-after-connect'
PLACEMENT_ARM_SALT = 'onboarding-trial-paywall-placement-arm'
SIGNUP = 'signup'
AFTER_CONNECT = 'after_connect'
BOTH = 'both'
PLACEMENT_ARMS = (SIGNUP, AFTER_CONNECT, BOTH)

# The stored field on ``users/{uid}`` per test (``database.users.get_onboarding_paywall_test_arms``).
TRIAL_TERMS_FIELD = 'trial_terms'
PLACEMENT_FIELD = 'placement'

# Test 1 only: the decline-moment test's control is the monthly 7-day trial.
TRIAL_TERMS_EXCLUSIVE_WITH = ('paywall-decline-offer',)


@dataclass(frozen=True)
class Test:
    key: str
    salt: str
    arms: tuple[str, ...]
    field: str
    exclusive_with: tuple[str, ...]


TRIAL_TERMS = Test(
    TRIAL_TERMS_KEY, TRIAL_TERMS_ARM_SALT, TRIAL_TERMS_ARMS, TRIAL_TERMS_FIELD, TRIAL_TERMS_EXCLUSIVE_WITH
)
PLACEMENT = Test(PLACEMENT_KEY, PLACEMENT_ARM_SALT, PLACEMENT_ARMS, PLACEMENT_FIELD, ())
TESTS = (TRIAL_TERMS, PLACEMENT)


@dataclass(frozen=True)
class Arms:
    """Each test's arm, or None for a reader outside it (the shipped paywall, no exposure)."""

    trial_terms: Optional[str] = None
    placement: Optional[str] = None


def arm_for(test: Test, uid: str) -> str:
    """One of ``test.arms`` in equal shares, from a hash of the uid alone."""
    index = int(omi_flags.rollout_hash(test.salt, uid) * len(test.arms))
    return test.arms[min(index, len(test.arms) - 1)]


def _enrolled(resolve: Callable[[str, str], Optional[omi_flags.Resolved]], key: str, uid: str) -> bool:
    rule = resolve(key, uid)
    return rule is not None and rule.enabled


def _owned_elsewhere(
    test: Test,
    uid: str,
    resolve: Callable[[str, str], Optional[omi_flags.Resolved]],
    platform: Optional[str],
) -> bool:
    """Superwall reserves the account, or a rule this test steps aside for enrolls it."""
    if omi_flags.superwall_reserves(uid, platform):
        return True
    return any(_enrolled(resolve, other, uid) for other in test.exclusive_with)


def eligible(reader: new_owner_offer.Reader) -> bool:
    """Eligibility checked only when first assigning an arm."""
    return reader.plan_is_free and not reader.stripe_customer and not reader.play_history and reader.trial_eligible


def assign(
    uid: str,
    *,
    resolve: Callable[[str, str], Optional[omi_flags.Resolved]],
    platform: Optional[str],
    play_client: bool,
    reader: Callable[[], new_owner_offer.Reader],
    stored: Callable[[], dict],
    store: Callable[[str, dict], None],
    create: bool = True,
    now: Optional[datetime] = None,
) -> Arms:
    """Each test's arm for this reader, assigning and storing one the first time an active rule
    enrolls an eligible reader. With ``create`` false only a stored arm is returned (a paywall outside
    onboarding reads the arm, it never enrolls). Lookups are passed in and run only as needed."""
    if play_client:
        return Arms()
    arms: dict[str, Optional[str]] = {}
    record: Optional[dict] = None
    facts: Optional[new_owner_offer.Reader] = None
    for test in TESTS:
        arms[test.field] = None
        if not _enrolled(resolve, test.key, uid):
            continue
        if _owned_elsewhere(test, uid, resolve, platform):
            continue
        if record is None:
            record = stored() or {}
        kept = _stored_arm(record, test)
        if kept is not None:
            arms[test.field] = kept
            continue
        if not create:
            continue
        if facts is None:
            facts = reader()
        if not eligible(facts):
            continue
        arm = arm_for(test, uid)
        store(test.field, {'arm': arm, 'assigned_at': now or datetime.now(timezone.utc)})
        arms[test.field] = arm
    return Arms(trial_terms=arms[TRIAL_TERMS_FIELD], placement=arms[PLACEMENT_FIELD])


def _stored_arm(record: dict, test: Test) -> Optional[str]:
    value = record.get(test.field)
    arm = value.get('arm') if isinstance(value, dict) else None
    return arm if arm in test.arms else None


def is_yearly_price(price_id: str) -> bool:
    """True only for a configured yearly plan price; anything unknown is not yearly."""
    if not price_id:
        return False
    if RECOGNIZED_STRIPE_PRICE_INTERVALS.get(price_id) == 'year':
        return True
    ladder = configured_ladder_prices().get(price_id)
    if ladder is not None:
        return ladder.get('interval') == 'year'
    return any(price_id == definition['annual_price_id'] for definition in get_paid_plan_definitions())


def monthly_trial_refused(
    uid: str,
    price_id: str,
    *,
    resolve: Callable[[str, str], Optional[omi_flags.Resolved]],
    stored: Callable[[], dict],
    platform: Optional[str],
) -> bool:
    """Free days on a non-yearly price, at checkout or by switching a trial's interval, for a reader
    stored in ``yearly_only`` while the rule still enrolls them and nothing else owns them (Superwall, or a
    rule in ``exclusive_with``).
    Only stored readers: a build that never asked keeps today's terms."""
    if is_yearly_price(price_id) or not _enrolled(resolve, TRIAL_TERMS_KEY, uid):
        return False
    # A rule this test steps aside for, widened after the arm was stored, keeps its own terms.
    if _owned_elsewhere(TRIAL_TERMS, uid, resolve, platform):
        return False
    return _stored_arm(stored() or {}, TRIAL_TERMS) == YEARLY_ONLY
