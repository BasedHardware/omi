"""Three onboarding paywall experiments, assigned here and nowhere else.

Test 1, ``TRIAL_TERMS_KEY`` (which plans carry the 7-day free trial):

- ``control``: both plans, as shipped.
- ``yearly_only``: yearly keeps the trial; monthly is sold without free days, charged at start.

Test 3, ``PLACEMENT_KEY`` (where onboarding offers the trial paywall):

- ``signup``: right after sign-up and consent, as shipped.
- ``after_connect``: when the reader leaves the Connect step, paired or not.
- ``both``: at sign-up, and again after Connect for a reader who did not start a trial there.

Hard or soft, start or end, ``HARD_POSITION_FLAG_KEY`` (whether the onboarding trial paywall can be closed,
and whether it comes right after sign-up or after the last onboarding step). Its arms and their shares
are the rule's payload, not code:

- ``{"arms": {"soft_start": 25, "hard_start": 25, "soft_end": 25, "hard_end": 25}}``: the four
  built-in arms by weight. ``soft_start`` is the shipped flow.
- An arm may instead be ``{"weight": 25, "position": "start" | "end", "dismissible": true | false}``,
  which is how a new arm is added without an app build: the phone is told ``position`` and
  ``dismissible``, never an arm name it has to know.
- A payload that does not parse, or has no positive weight, enrolls nobody.
- ``"max_version": {"ios": "1.0.618"}`` beside ``arms`` is the highest released app version per
  platform. A phone of that platform on a higher version (a build under App Review or in testing), or
  one that sends no readable version, is outside the test for that call: nothing is assigned and a
  stored arm is not returned, until the same account asks from a released version. A platform
  without a value has no limit.

Unlike Tests 1 and 3 it includes readers Superwall reserves: the phone moves and locks whichever
paywall the reader gets. Where it enrolls a reader, Test 3 (the same placement question) steps aside
and assigns nothing. A stored arm is returned while the payload still names it, at any weight: weight 0
stops new assignment to an arm, removing the arm puts its readers back on the shipped flow.

Each test's enrollment is its Omi flag store rule: the rollout percentage is the share of eligible
readers enrolled, and an absent, inactive or 0% rule enrolls nobody. The arm is a separate hash of the
uid per test (``*_ARM_SALT``), so the two tests split the same traffic independently and a rollout
change never moves a reader between arms.

A reader is assigned once, by ``assign`` (``POST /v1/payments/onboarding-paywall-tests``, asked only by
app builds that can show every arm), and the arm is stored on the user document. Later reads return
the stored arm while the rule still enrolls the reader; switching the rule off puts everyone back on
the shipped paywall. Builds that never ask are never assigned, so checkout never refuses them.
The hard/soft, start/end test is assigned only to a build that says it can move and lock the paywall
(``paywall_plan``): store builds from before it ask the same endpoint and would otherwise be handed an
arm they cannot show.

First assignment requires a free account that is still trial-eligible and has no Stripe or Google
Play billing history. Tests 1 and 3: both new and stored arms apply only on Stripe builds where
Superwall does not reserve the reader's platform. With no platform header, the account-wide
reservation applies.
Test 1 also steps aside for the decline-moment test (``paywall-decline-offer``), whose control
offers the monthly free trial.

Checkout and changes to a running trial both enforce the stored ``yearly_only`` arm on non-yearly
prices while its rule enrolls the reader and neither higher-priority experiment takes precedence.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from config.plan_catalog import RECOGNIZED_STRIPE_PRICE_INTERVALS, configured_ladder_prices
from database.announcements import compare_versions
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

HARD_POSITION_FLAG_KEY = 'onboarding-paywall-hard-position'
HARD_POSITION_ARM_SALT = 'onboarding-paywall-hard-position-arm'
POSITION_START = 'start'
POSITION_END = 'end'
POSITIONS = (POSITION_START, POSITION_END)
SOFT_START = 'soft_start'
# name -> (position, dismissible): the arms a payload may name by weight alone.
BUILT_IN_PAYWALL_ARMS = {
    SOFT_START: (POSITION_START, True),
    'hard_start': (POSITION_START, False),
    'soft_end': (POSITION_END, True),
    'hard_end': (POSITION_END, False),
}
MAX_PAYWALL_ARMS = 12
MAX_ARM_NAME_LENGTH = 40
# Payload key: platform -> the highest released app version the test runs on.
MAX_VERSION_KEY = 'max_version'
# What ``compare_versions`` reads exactly: 1.0.618 or 1.0.618+1890. Anything else it would read as 0.0.0.
_APP_VERSION = re.compile(r'v?\d+(\.\d+){0,2}(\+\d+)?')

# The stored field on ``users/{uid}`` per test (``database.users.get_onboarding_paywall_test_arms``).
TRIAL_TERMS_FIELD = 'trial_terms'
PLACEMENT_FIELD = 'placement'
HARD_POSITION_FIELD = 'hard_position'

# Pairing-gated annual-trial test. The assignment is persisted before pairing;
# its stored treatment remains enforced after the rule stops new enrollment.
PAIRING_TRIAL_KEY = 'pairing-gated-annual-trial'
PAIRING_TRIAL_ARM_SALT = 'pairing-gated-annual-trial-arm'
PAIRING_TRIAL_FIELD = 'pairing_trial'
PAIRING_TRIAL_CONTROL = 'control'
PAIRING_TRIAL_AFTER_PAIRING = 'after_pairing'
PAIRING_TRIAL_ARMS = (PAIRING_TRIAL_CONTROL, PAIRING_TRIAL_AFTER_PAIRING)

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
class PaywallArm:
    """One arm of the hard/soft, start/end test: what the phone does, and its share of new readers."""

    name: str
    weight: float
    position: str
    dismissible: bool


@dataclass(frozen=True)
class Arms:
    """Each test's arm, or None for a reader outside it (the shipped paywall, no exposure)."""

    trial_terms: Optional[str] = None
    placement: Optional[str] = None
    hard_position: Optional[PaywallArm] = None
    pairing_trial: Optional[str] = None
    pairing_trial_assigned: bool = False


def paywall_arms(payload: Optional[str]) -> tuple[PaywallArm, ...]:
    """The arms a ``HARD_POSITION_FLAG_KEY`` rule payload defines, in its order. Empty when any part of it
    is wrong: a typo never reweights the test, it enrolls nobody."""
    try:
        raw = json.loads(payload) if payload else None
    except ValueError:
        return ()
    declared = raw.get('arms') if isinstance(raw, dict) else None
    if not isinstance(declared, dict) or not 0 < len(declared) <= MAX_PAYWALL_ARMS:
        return ()
    arms = []
    for name, value in declared.items():
        if not isinstance(name, str) or not name or len(name) > MAX_ARM_NAME_LENGTH or not name.isascii():
            return ()
        built_in = BUILT_IN_PAYWALL_ARMS.get(name)
        spec = value if isinstance(value, dict) else {'weight': value}
        weight = spec.get('weight')
        position = spec.get('position', built_in[0] if built_in else None)
        dismissible = spec.get('dismissible', built_in[1] if built_in else None)
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not 0 <= weight <= 1_000_000:
            return ()
        if position not in POSITIONS or not isinstance(dismissible, bool):
            return ()
        arms.append(PaywallArm(name, float(weight), position, dismissible))
    return tuple(arms) if sum(arm.weight for arm in arms) > 0 else ()


def _app_version(value: object) -> Optional[str]:
    text = value.strip() if isinstance(value, str) else ''
    return text if _APP_VERSION.fullmatch(text) else None


def within_max_version(payload: Optional[str], platform: Optional[str], version: Optional[str]) -> bool:
    """False for a phone a ``HARD_POSITION_FLAG_KEY`` rule payload's ``max_version`` leaves out: its
    platform has a highest released version there, and the phone's own is above it, missing or
    unreadable. That is a build nobody outside App Review and testing has, and App Review must see the
    shipped flow. A limit that is not ``{platform: version}`` leaves every phone out: a typo never lets
    a build in."""
    try:
        raw = json.loads(payload) if payload else None
    except ValueError:
        return True  # no arms either: ``paywall_arms`` enrolls nobody
    if not isinstance(raw, dict) or MAX_VERSION_KEY not in raw:
        return True
    limits = raw[MAX_VERSION_KEY]
    if not isinstance(limits, dict) or not all(
        name in omi_flags.FLAG_PLATFORMS and _app_version(limit) for name, limit in limits.items()
    ):
        return False
    named = platform.strip().lower() if isinstance(platform, str) else None
    limit = _app_version(limits.get(named))
    if limit is None:
        return True
    asked = _app_version(version)
    return asked is not None and compare_versions(asked, limit) <= 0


def paywall_arm_for(arms: tuple[PaywallArm, ...], uid: str) -> PaywallArm:
    """One of ``arms`` by weight, from a hash of the uid alone (its own salt, so a rollout change or
    another test's split never decides it)."""
    point = omi_flags.rollout_hash(HARD_POSITION_ARM_SALT, uid) * sum(arm.weight for arm in arms)
    reached = 0.0
    for arm in arms:
        reached += arm.weight
        if arm.weight > 0 and point < reached:
            return arm
    return next(arm for arm in reversed(arms) if arm.weight > 0)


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
    paywall_plan: bool = True,
    now: Optional[datetime] = None,
) -> Arms:
    """Each test's arm for this reader, assigning and storing one the first time an active rule
    enrolls an eligible reader. With ``create`` false only a stored arm is returned (a paywall outside
    onboarding reads the arm, it never enrolls). ``paywall_plan`` false is a build that cannot move or
    lock the paywall: it is never assigned to the hard/soft, start/end test. Lookups are passed in and
    run only as needed."""
    if play_client:
        return Arms()
    arms: dict[str, Optional[str]] = {}
    record: Optional[dict] = None
    facts: Optional[new_owner_offer.Reader] = None

    def read_record() -> dict:
        nonlocal record
        if record is None:
            record = stored() or {}
        return record

    def read_facts() -> new_owner_offer.Reader:
        nonlocal facts
        if facts is None:
            facts = reader()
        return facts

    hard_position = _hard_position(
        uid,
        resolve=resolve,
        record=read_record,
        facts=read_facts,
        store=store,
        create=create and paywall_plan,
        now=now,
    )
    for test in TESTS:
        arms[test.field] = None
        # The hard/soft, start/end test decides this reader's placement: Test 3 assigns nothing.
        if test is PLACEMENT and hard_position is not None:
            continue
        if not _enrolled(resolve, test.key, uid):
            continue
        if _owned_elsewhere(test, uid, resolve, platform):
            continue
        kept = _stored_arm(read_record(), test)
        if kept is not None:
            arms[test.field] = kept
            continue
        if not create:
            continue
        if not eligible(read_facts()):
            continue
        arm = arm_for(test, uid)
        store(test.field, {'arm': arm, 'assigned_at': now or datetime.now(timezone.utc)})
        arms[test.field] = arm
    pairing_trial, pairing_trial_assigned = _assign_pairing_trial(
        uid,
        resolve=resolve,
        record=read_record,
        facts=read_facts,
        store=store,
        create=create,
        now=now,
    )
    return Arms(
        trial_terms=arms[TRIAL_TERMS_FIELD],
        placement=arms[PLACEMENT_FIELD],
        hard_position=hard_position,
        pairing_trial=pairing_trial,
        pairing_trial_assigned=pairing_trial_assigned,
    )


def pairing_trial_arm_for(uid: str) -> str:
    """Stable 90/10 account split, independent of other experiment salts."""
    return (
        PAIRING_TRIAL_CONTROL
        if omi_flags.rollout_hash(PAIRING_TRIAL_ARM_SALT, uid) < 0.9
        else PAIRING_TRIAL_AFTER_PAIRING
    )


def pairing_trial_arm(stored: object) -> Optional[str]:
    value = stored.get(PAIRING_TRIAL_FIELD) if isinstance(stored, dict) else None
    arm = value.get('arm') if isinstance(value, dict) else None
    return arm if arm in PAIRING_TRIAL_ARMS else None


def _assign_pairing_trial(
    uid: str,
    *,
    resolve: Callable[[str, str], Optional[omi_flags.Resolved]],
    record: Callable[[], dict],
    facts: Callable[[], new_owner_offer.Reader],
    store: Callable[[str, dict], None],
    create: bool,
    now: Optional[datetime],
) -> tuple[Optional[str], bool]:
    """Return a sticky stored arm, or enroll one eligible reader while the rule is active."""
    rule = resolve(PAIRING_TRIAL_KEY, uid)
    if rule is None or not rule.enabled:
        return None, False
    kept = pairing_trial_arm(record())
    if kept is not None:
        return kept, False
    if not create or not eligible(facts()):
        return None, False
    arm = pairing_trial_arm_for(uid)
    store(PAIRING_TRIAL_FIELD, {'arm': arm, 'assigned_at': now or datetime.now(timezone.utc)})
    return arm, True


def _hard_position(
    uid: str,
    *,
    resolve: Callable[[str, str], Optional[omi_flags.Resolved]],
    record: Callable[[], dict],
    facts: Callable[[], new_owner_offer.Reader],
    store: Callable[[str, dict], None],
    create: bool,
    now: Optional[datetime],
) -> Optional[PaywallArm]:
    """This reader's arm of the hard/soft, start/end test, assigning one the first time. A stored arm
    the payload no longer names is never replaced: that reader is back on the shipped flow."""
    rule = resolve(HARD_POSITION_FLAG_KEY, uid)
    if rule is None or not rule.enabled:
        return None
    arms = paywall_arms(rule.payload)
    if not arms:
        return None
    kept = record().get(HARD_POSITION_FIELD)
    kept_name = kept.get('arm') if isinstance(kept, dict) else None
    if kept_name:
        return next((arm for arm in arms if arm.name == kept_name), None)
    if not create or not eligible(facts()):
        return None
    arm = paywall_arm_for(arms, uid)
    store(HARD_POSITION_FIELD, {'arm': arm.name, 'assigned_at': now or datetime.now(timezone.utc)})
    return arm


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


def is_yearly_subscription(subscription: object) -> bool:
    """True when a Stripe subscription's first item is a recognized annual plan."""
    if not isinstance(subscription, Mapping):
        return False
    items = subscription.get('items')
    data = items.get('data') if isinstance(items, Mapping) else None
    if not isinstance(data, list) or not data or not isinstance(data[0], Mapping):
        return False
    price = data[0].get('price')
    price_id = price.get('id') if isinstance(price, Mapping) else price if isinstance(price, str) else None
    return isinstance(price_id, str) and is_yearly_price(price_id)


def has_yearly_price(subscription: object) -> bool:
    """Whether a Stripe subscription snapshot or previous_attributes contains an annual item."""
    if not isinstance(subscription, Mapping):
        return False
    items = subscription.get('items')
    data = items.get('data') if isinstance(items, Mapping) else None
    if not isinstance(data, list) or not data or not isinstance(data[0], Mapping):
        return False
    item = data[0]
    price = item.get('price')
    price_id = price.get('id') if isinstance(price, Mapping) else None
    if not isinstance(price_id, str):
        price_id = item.get('price') if isinstance(item.get('price'), str) else None
    return isinstance(price_id, str) and is_yearly_price(price_id)


def subscription_price_changed(previous: object, current: object) -> bool:
    """Whether a Stripe subscription update changed the first item's price."""

    def first_price_id(value: object) -> Optional[str]:
        if not isinstance(value, Mapping):
            return None
        items = value.get('items')
        data = items.get('data') if isinstance(items, Mapping) else None
        item = data[0] if isinstance(data, list) and data and isinstance(data[0], Mapping) else None
        price = item.get('price') if item else None
        price_id = price.get('id') if isinstance(price, Mapping) else price if isinstance(price, str) else None
        return price_id if isinstance(price_id, str) and price_id else None

    before = first_price_id(previous)
    after = first_price_id(current)
    return before is not None and after is not None and before != after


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
