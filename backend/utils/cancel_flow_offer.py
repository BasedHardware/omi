"""Cancel-flow offer test for trial cancellers and yearly payers (product/experiments/cancel-flow-offer.md).

The live stay offer (``utils.retention_offer``, 50% off 3 months) reaches paid monthly subscribers only.
This test covers the readers it never reaches, on the last cancel step, by the reason they chose:

- a trial, reason ``too_expensive``: the yearly plan at US$199 for the first year, billed when the trial
  ends (a monthly trial switches to yearly; a yearly trial keeps its plan);
- a trial, any other reason: 14 more free trial days;
- a paid yearly subscription, reason ``too_expensive``: the next year at US$199.

A paid yearly subscription with any other reason is not in the test (no free-time path without turning
it into a trial). Paid monthly subscriptions keep the live offer and never enter.

Enrollment is the Omi flag store rule ``OFFER_FLAG_KEY``: its rollout percentage is the share of eligible
readers enrolled; an absent, inactive or 0% rule enrolls nobody. The arm (``control`` or ``offer``,
half each) is a separate hash of the uid, so a rollout change never moves a reader between arms. Every
eligibility rule runs before the arm, so both arms see the same readers. The rule's payload must name
the other tests to stay out of (``{"exclusive_with": [...]}``); without it nobody is enrolled. A reader
assigned an arm of test 1 (``paywall-trial-yearly-only``, stored at ``users/{uid}.paywall_tests.trial_terms``)
is never in this test, whatever the payload says: its ``yearly_only`` arm sells monthly without free days.

Money. Once per Stripe customer, ever, across this test and the live stay offer: a customer who took
either is never offered again, and neither is one with a refunded or disputed charge. The US$199 is the
live coupon ``COUPON_ID`` (US$70.91 off once) on the US$269.91 yearly price; any other amount refuses
the offer, so the price shown is the price charged. Writes are serialized per customer and carry fixed
idempotency keys, the same scheme as ``utils.retention_offer``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Optional

import stripe

from config import prepaid_code_redeem
from utils import offer_redemption, omi_flags
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

OFFER_FLAG_KEY = 'cancel-flow-offer'
# Salt for the arm hash, distinct from the rollout hash (``omi_flags`` buckets on ``OFFER_FLAG_KEY``).
ARM_HASH_KEY = 'cancel-flow-offer-arm'

CONTROL = 'control'
OFFER = 'offer'
ARMS = (CONTROL, OFFER)

# What the ``offer`` arm shows.
TRIAL_EXTENSION = 'trial_extension'
FIRST_YEAR = 'first_year_199'  # yearly trial or paid yearly: the coming year at US$199
SWITCH_TO_YEARLY = 'yearly_first_year_199'  # monthly trial: switch to yearly, first year at US$199
OFFERS = (TRIAL_EXTENSION, FIRST_YEAR, SWITCH_TO_YEARLY)

# Test 1 (trial only on yearly) stores its arm on the user document; any stored arm keeps a reader out.
TRIAL_TERMS_TEST_FIELD = 'trial_terms'

TOO_EXPENSIVE = 'too_expensive'
EXTENSION_DAYS = 14

COUPON_ID = 'omi-yearly-switch-first-year-199'
FIRST_YEAR_TOTAL = 19900  # minor units, USD
CURRENCY = 'usd'
OFFER_PLAN_IDS = frozenset({'unlimited_v2'})  # Omi Pro, the only plan sold


@dataclass(frozen=True)
class Terms:
    """What the offer arm shows; amounts in USD minor units, dates in epoch seconds."""

    offer: str
    group: Optional[str] = None  # original cohort is available on first acceptance
    trial_end: Optional[int] = None  # trial_extension: the new trial end
    extension_days: Optional[int] = None
    first_year_amount: Optional[int] = None
    monthly_equivalent_amount: Optional[int] = None
    renewal_amount: Optional[int] = None
    charge_date: Optional[int] = None
    currency: str = CURRENCY
    # Not shown: the Stripe objects the write needs.
    yearly_price_id: Optional[str] = None
    original_unit_amount: Optional[int] = None
    original_price_id: Optional[str] = None

    def quote_id(self, subscription_id: str, reason: Optional[str]) -> str:
        # Stable across workers. Both the visible terms and the billed Stripe price belong to this quote.
        payload = json.dumps([1, subscription_id, reason, asdict(self)], sort_keys=True, separators=(',', ':'))
        return hashlib.sha256(payload.encode()).hexdigest()


@dataclass(frozen=True)
class Decision:
    """``arm`` is None when the reader is not in the test; ``reason`` then says why."""

    arm: Optional[str] = None
    reason: Optional[str] = None
    terms: Optional[Terms] = None


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def arm_for(uid: str) -> str:
    """``control`` or ``offer``, half each, from a hash of the uid alone."""
    index = int(omi_flags.rollout_hash(ARM_HASH_KEY, uid) * len(ARMS))
    return ARMS[min(index, len(ARMS) - 1)]


def exclusive_with(payload: Optional[str]) -> Optional[tuple[str, ...]]:
    """The other tests' rule keys from the payload; None (enroll nobody) when it is missing or unreadable."""
    if not payload:
        return None
    try:
        value = json.loads(payload)
    except ValueError:
        return None
    keys = value.get('exclusive_with') if isinstance(value, dict) else None
    if not isinstance(keys, list) or not all(isinstance(key, str) and key for key in keys):
        return None
    return tuple(keys)


def _plan_prices() -> Optional[tuple[str, str]]:
    """(monthly, yearly) configured price ids of Omi Pro."""
    from utils.subscription import get_paid_plan_definitions

    for definition in get_paid_plan_definitions():
        plan = definition['plan_type']
        if getattr(plan, 'value', plan) in OFFER_PLAN_IDS and not definition.get('legacy'):
            monthly, yearly = definition.get('monthly_price_id'), definition.get('annual_price_id')
            if monthly and yearly:
                return monthly, yearly
    return None


def _has_discount(sub: Any) -> bool:
    return bool(_get(sub, 'discount')) or bool(_get(sub, 'discounts'))


def _group(sub: Any, now: int) -> Optional[str]:
    status = _get(sub, 'status')
    interval = _get(_get(_get(_get(_get(sub, 'items'), 'data')[0], 'price'), 'recurring') or {}, 'interval')
    trial_end = int(_get(sub, 'trial_end') or 0)
    if status == 'trialing' and trial_end > now:
        return {'month': 'monthly_trial', 'year': 'yearly_trial'}.get(interval)
    if status == 'active' and trial_end <= now and interval == 'year':
        return 'paid_yearly'
    return None


def _offer_for(group: str, reason: Optional[str]) -> Optional[str]:
    if reason == TOO_EXPENSIVE:
        return SWITCH_TO_YEARLY if group == 'monthly_trial' else FIRST_YEAR
    return TRIAL_EXTENSION if group in ('monthly_trial', 'yearly_trial') else None


def _charge_history_refusal(customer_id: str, list_charges: Callable) -> Optional[str]:
    """Only a complete Stripe list with explicit refund/dispute fields establishes eligibility."""
    seen = set()
    params = {'customer': customer_id, 'limit': 100}
    while True:
        page = list_charges(**params)
        rows = _get(page, 'data')
        more = _get(page, 'has_more')
        if _get(page, 'object') != 'list' or not isinstance(rows, list) or not isinstance(more, bool):
            return 'unavailable'
        if not rows and (more or seen):
            return 'unavailable'
        for row in rows:
            charge_id = _get(row, 'id')
            amount = _get(row, 'amount_refunded')
            refunded, disputed = _get(row, 'refunded'), _get(row, 'disputed')
            if (
                _get(row, 'object') != 'charge'
                or _get(row, 'customer') != customer_id
                or not isinstance(charge_id, str)
                or not charge_id.strip()
                or charge_id.strip() != charge_id
                or charge_id in seen
                or type(amount) is not int
                or amount < 0
                or not isinstance(refunded, bool)
                or not isinstance(disputed, bool)
            ):
                return 'unavailable'
            if amount or refunded or disputed:
                return 'refund'
            seen.add(charge_id)
        if not more:
            return None
        params['starting_after'] = rows[-1]['id']


def evaluate(
    sub: Any,
    customer: Any,
    reason: Optional[str],
    *,
    charges: Callable,
    coupon: Callable[[], Any],
    yearly_price: Callable[[str], Any],
    now: Optional[int] = None,
) -> tuple[Optional[Terms], str]:
    """The offer this subscription would get, or (None, why not). Stripe lookups run only as needed."""
    now = int(now if now is not None else time.time())
    if sub is None:
        return None, 'no_subscription'
    sub_metadata = _get(sub, 'metadata') or {}
    if _get(sub_metadata, prepaid_code_redeem.SUBSCRIPTION_MARKER) == '1':
        return None, 'prepaid'
    if _get(sub_metadata, offer_redemption.CANCEL_APPLIED) or _get(sub_metadata, offer_redemption.STAY_APPLIED):
        return None, 'already_used'
    if _get(sub, 'cancel_at_period_end') or _get(sub, 'cancel_at'):
        return None, 'cancel_scheduled'
    if _get(sub, 'schedule'):
        return None, 'scheduled_change'
    if _get(sub, 'pending_update'):
        return None, 'pending_update'
    if _get(sub, 'pause_collection'):
        return None, 'paused'
    if (_get(sub, 'collection_method') or 'charge_automatically') != 'charge_automatically':
        return None, 'collection_method'
    if _has_discount(sub):
        return None, 'already_discounted'
    items = _get(_get(sub, 'items'), 'data') or []
    if len(items) != 1 or int(_get(items[0], 'quantity', 1) or 1) != 1:
        return None, 'items'
    group = _group(sub, now)
    if group is None:
        return None, 'not_offered'
    offer = _offer_for(group, reason)
    if offer is None:
        return None, 'no_offer'
    price = _get(items[0], 'price')
    if _get(sub, 'currency') != CURRENCY or _get(price, 'currency') != CURRENCY:
        return None, 'currency'
    interval_count = _get(_get(price, 'recurring'), 'interval_count')
    amount = _get(price, 'unit_amount')
    if type(interval_count) is not int or interval_count != 1 or type(amount) is not int or amount <= 0:
        return None, 'not_offered'
    prices = _plan_prices()
    if prices is None or _get(price, 'id') != prices[0 if group == 'monthly_trial' else 1]:
        return None, 'not_offered'
    customer_metadata = _get(customer, 'metadata') or {}
    claimed = _get(customer_metadata, offer_redemption.CANCEL_CLAIM)
    if (claimed and claimed != _get(sub, 'id')) or _get(customer_metadata, offer_redemption.STAY_CLAIM):
        return None, 'already_used'
    refusal = _charge_history_refusal(customer['id'], charges)
    if refusal:
        return None, refusal

    trial_end = int(_get(sub, 'trial_end') or 0)
    if offer == TRIAL_EXTENSION:
        new_end = trial_end + EXTENSION_DAYS * 86400
        return (
            Terms(
                offer=offer,
                group=group,
                trial_end=new_end,
                extension_days=EXTENSION_DAYS,
                original_unit_amount=amount,
                original_price_id=_get(price, 'id'),
            ),
            'eligible',
        )

    yearly_id = prices[1]
    yearly = price if offer == FIRST_YEAR else yearly_price(yearly_id)
    recurring = _get(yearly, 'recurring') or {}
    if (
        _get(yearly, 'id') != yearly_id
        or _get(yearly, 'active') is False
        or _get(yearly, 'currency') != CURRENCY
        or _get(recurring, 'interval') != 'year'
        or type(_get(recurring, 'interval_count')) is not int
        or _get(recurring, 'interval_count') != 1
    ):
        return None, 'no_yearly_price'
    renewal = int(_get(yearly, 'unit_amount') or 0)
    off = coupon()
    if (
        off is None
        or _get(off, 'valid') is False
        or _get(off, 'duration') != 'once'
        or _get(off, 'currency') != CURRENCY
        or _get(off, 'percent_off')
        or renewal - int(_get(off, 'amount_off') or 0) != FIRST_YEAR_TOTAL
    ):
        # The coupon or the yearly price moved: the US$199 on screen would not be the charge.
        return None, 'offer_unconfigured'
    charge_date = trial_end if group != 'paid_yearly' else int(_get(sub, 'current_period_end') or 0)
    if charge_date <= now:
        return None, 'status'
    return (
        Terms(
            offer=offer,
            group=group,
            first_year_amount=FIRST_YEAR_TOTAL,
            monthly_equivalent_amount=round(FIRST_YEAR_TOTAL / 12),
            renewal_amount=renewal,
            charge_date=charge_date,
            yearly_price_id=yearly_id,
            original_unit_amount=amount,
            original_price_id=_get(price, 'id'),
        ),
        'eligible',
    )


def decide(
    uid: str,
    reason: Optional[str],
    *,
    resolve: Callable[[str, str], Optional[omi_flags.Resolved]],
    terms: Callable[[], tuple[Optional[Terms], str]],
    paywall_tests: Callable[[], Optional[dict]],
) -> Decision:
    """Whether this reader is in the test and in which arm. ``paywall_tests`` (the stored onboarding test arms)
    and ``terms`` (Stripe) run only when the rule enrolls the reader."""
    rule = resolve(OFFER_FLAG_KEY, uid)
    if rule is None or not rule.enabled:
        return Decision(reason='not_enrolled')
    others = exclusive_with(rule.payload)
    if others is None:
        record_fallback(
            component='feature_flags',
            from_mode='cancel_flow_offer',
            to_mode='disabled',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return Decision(reason='payload_invalid')
    for key in others:
        other = resolve(key, uid)
        if other is not None and other.enabled:
            return Decision(reason='other_experiment')
    if in_trial_terms_test(paywall_tests()):
        return Decision(reason='other_experiment')
    offer_terms, why = terms()
    if offer_terms is None:
        return Decision(reason=why)
    return Decision(arm=arm_for(uid), reason='eligible', terms=offer_terms)


def in_trial_terms_test(record: Optional[dict]) -> bool:
    """Any arm stored for test 1; an absent or malformed field is not an arm."""
    value = (record or {}).get(TRIAL_TERMS_TEST_FIELD) if isinstance(record, dict) else None
    arm = value.get('arm') if isinstance(value, dict) else None
    return isinstance(arm, str) and bool(arm)


def _lookups() -> dict:
    def coupon():
        try:
            return stripe.Coupon.retrieve(COUPON_ID)
        except stripe.InvalidRequestError:
            return None

    return {'charges': stripe.Charge.list, 'coupon': coupon, 'yearly_price': stripe.Price.retrieve}


def terms_for(subscription_id: Optional[str], reason: Optional[str]) -> tuple[Optional[Terms], str]:
    """Never raises: a Stripe failure keeps the reader out of the test (today's screen)."""
    if not subscription_id:
        return None, 'no_subscription'
    try:
        sub, customer = offer_redemption.retrieve_subscription(subscription_id)
        return evaluate(sub, customer, reason, **_lookups())
    except Exception as exc:  # noqa: BLE001 - the offer is optional
        logger.warning('cancel flow offer lookup failed: %s', type(exc).__name__)
        return None, 'unavailable'


def _receipt(quote_id: str, reason: Optional[str], offer: str) -> str:
    return hashlib.sha256(json.dumps([quote_id, reason, offer]).encode()).hexdigest()


def apply_params(sub: Any, terms: Terms, receipt: str) -> dict:
    """The one Stripe write for this offer. Never charges now: every change bills at the next invoice."""
    # A cancellation can land after eligibility was read. This write only owns the offer terms.
    params: dict = {'metadata': {offer_redemption.CANCEL_APPLIED: terms.offer, offer_redemption.CANCEL_QUOTE: receipt}}
    if terms.offer == TRIAL_EXTENSION:
        params.update(trial_end=terms.trial_end, proration_behavior='none')
    elif terms.offer == FIRST_YEAR:
        params['discounts'] = [{'coupon': COUPON_ID}]
    elif terms.offer == SWITCH_TO_YEARLY:
        item_id = _get(_get(_get(sub, 'items'), 'data')[0], 'id')
        # Same as the in-trial interval change in routers.payment: keep the trial, swap the price, no proration.
        params.update(
            items=[{'id': item_id, 'price': terms.yearly_price_id}],
            proration_behavior='none',
            payment_behavior='error_if_incomplete',
            trial_end=int(_get(sub, 'trial_end')),
            discounts=[{'coupon': COUPON_ID}],
        )
    else:
        raise ValueError('not_offered')
    return params


def accept(
    uid: str,
    subscription_id: str,
    reason: Optional[str],
    resolve: Callable,
    paywall_tests: Callable[[], Optional[dict]],
    *,
    quote_id: Optional[str],
) -> Terms:
    """Apply this reader's offer once. Raises ValueError(reason) when it is not theirs to take;
    a matching retry returns the stored offer identifier.

    One redemption per Stripe customer: a per-customer lease serializes workers; the claim (customer
    metadata naming this subscription) carries a per-customer idempotency key; the write carries a fixed
    per-subscription key and stamps the subscription, so a retry replays it and never applies twice.
    """
    if not quote_id:
        raise ValueError('quote_required')
    _, customer = offer_redemption.retrieve_subscription(subscription_id)
    customer_id = customer['id']
    token = offer_redemption.acquire_lock(customer_id)
    if not token:
        raise ValueError('in_progress')
    try:
        # Decide only on state read under the lease.
        sub, customer = offer_redemption.retrieve_subscription(subscription_id, expected_customer=customer_id)
        applied = _get(_get(sub, 'metadata'), offer_redemption.CANCEL_APPLIED)
        if applied:
            metadata = customer['metadata']
            if metadata.get(offer_redemption.CANCEL_CLAIM) != subscription_id or metadata.get(
                offer_redemption.STAY_CLAIM
            ):
                raise ValueError('already_used')
            if applied not in OFFERS or sub['metadata'].get(offer_redemption.CANCEL_QUOTE) != _receipt(
                quote_id, reason, applied
            ):
                raise ValueError('stale_quote')
            return Terms(offer=applied)
        decision = decide(
            uid,
            reason,
            resolve=resolve,
            terms=lambda: evaluate(sub, customer, reason, **_lookups()),
            paywall_tests=paywall_tests,
        )
        if decision.arm != OFFER or decision.terms is None:
            raise ValueError('control' if decision.arm == CONTROL else decision.reason)
        terms = decision.terms
        if terms.quote_id(subscription_id, reason) != quote_id:
            raise ValueError('stale_quote')
        offer_redemption.hold_lock(customer_id, token)
        offer_redemption.claim(customer_id, subscription_id, offer_redemption.CANCEL_CLAIM)
        # A claim is a separate network write. Billing terms may have moved while it was in flight.
        current = stripe.Subscription.retrieve(subscription_id, expand=['items.data.price', 'discounts'])
        billing_fields = (
            'id',
            'customer',
            'items',
            'status',
            'currency',
            'trial_end',
            'current_period_end',
            'schedule',
            'pending_update',
            'pause_collection',
            'collection_method',
            'discounts',
            'discount',
        )
        if any(current.get(field) != sub.get(field) for field in billing_fields):
            raise ValueError('stale_quote')
        offer_redemption.hold_lock(customer_id, token)
        _apply(sub, terms, _receipt(quote_id, reason, terms.offer))
        return terms
    finally:
        offer_redemption.release_lock(customer_id, token)


def _apply(sub: Any, terms: Terms, receipt: str) -> None:
    subscription_id = _get(sub, 'id')
    try:
        stripe.Subscription.modify(
            subscription_id,
            idempotency_key=f'cancel-flow-offer-apply-{subscription_id}',
            **apply_params(sub, terms, receipt),
        )
        return
    except stripe.StripeError as exc:
        logger.warning('cancel flow offer write failed: %s', type(exc).__name__)
        current = stripe.Subscription.retrieve(subscription_id)
    metadata = _get(current, 'metadata') or {}
    if (
        metadata.get(offer_redemption.CANCEL_APPLIED) == terms.offer
        and metadata.get(offer_redemption.CANCEL_QUOTE) == receipt
    ):
        return  # the write landed even though the response failed
    raise ValueError('unavailable')
