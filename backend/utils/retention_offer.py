"""Cancel-flow retention offer: 50% off the next 3 monthly invoices, once per Stripe customer.

Offered on the last step of the in-app cancel flow. Accepting applies the coupon to the
live subscription and clears any scheduled cancellation, so the reader stays subscribed.
"""

import hashlib
import json
import logging
from dataclasses import dataclass, replace
from typing import Any, Optional

import stripe

from config import prepaid_code_redeem
from database import users as users_db
from utils import local_currency, offer_redemption

logger = logging.getLogger(__name__)

COUPON_ID = 'omi-retention-50off-3mo'
PERCENT_OFF = 50
DURATION_MONTHS = 3
_ELIGIBLE_STATUSES = frozenset({'active', 'past_due'})


@dataclass(frozen=True)
class RetentionOffer:
    eligible: bool
    reason: str
    percent_off: int = PERCENT_OFF
    duration_months: int = DURATION_MONTHS
    regular_amount: Optional[int] = None  # minor units
    discounted_amount: Optional[int] = None  # minor units
    currency: Optional[str] = None
    resume_token: Optional[str] = None


def _ineligible(reason: str) -> RetentionOffer:
    return RetentionOffer(eligible=False, reason=reason)


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _has_retention_coupon(sub: Any) -> bool:
    """Whether our stay coupon is already on the subscription (needs ``discounts`` expanded)."""
    for discount in _get(sub, 'discounts') or []:
        coupon = _get(_get(discount, 'source'), 'coupon') or _get(discount, 'coupon')
        if _get(coupon, 'id', coupon) == COUPON_ID:
            return True
    legacy = _get(sub, 'discount')
    return bool(legacy) and _get(_get(legacy, 'coupon'), 'id') == COUPON_ID


def _has_discount(sub: Any) -> bool:
    if _get(sub, 'discount'):
        return True
    return bool(_get(sub, 'discounts'))


def _has_cancel_offer(sub: Any, customer: Any) -> bool:
    return bool(
        _get(_get(customer, 'metadata'), offer_redemption.CANCEL_CLAIM)
        or _get(_get(sub, 'metadata'), offer_redemption.CANCEL_APPLIED)
    )


def evaluate(sub: Any, customer: Any) -> RetentionOffer:
    """Pure eligibility check over a retrieved Stripe subscription (with price) and its customer."""
    if sub is None:
        return _ineligible('no_subscription')
    # A prepaid no-card plan ends on its own; accepting would clear cancel_at and renew it unpaid.
    # A "once" code leaves no discount after its first invoice, so the discount check alone misses it.
    if _get(_get(sub, 'metadata') or {}, prepaid_code_redeem.SUBSCRIPTION_MARKER) == '1':
        return _ineligible('prepaid')
    if _get(sub, 'status') not in _ELIGIBLE_STATUSES:
        return _ineligible('status')
    if _has_cancel_offer(sub, customer) or _get(_get(sub, 'metadata') or {}, offer_redemption.STAY_APPLIED):
        return _ineligible('already_used')
    if _get(sub, 'schedule'):
        return _ineligible('scheduled_change')
    if _has_discount(sub):
        return _ineligible('already_discounted')
    metadata = _get(customer, 'metadata') or {}
    claimed_by = _get(metadata, offer_redemption.STAY_CLAIM)
    if claimed_by and claimed_by != _get(sub, 'id'):
        return _ineligible('already_used')
    scheduled = bool(_get(sub, 'cancel_at_period_end') or _get(sub, 'cancel_at'))
    if claimed_by and (_get(metadata, offer_redemption.STAY_RESUME) == '1') != scheduled:
        return _ineligible('renewal_changed')
    items = _get(_get(sub, 'items'), 'data') or []
    if len(items) != 1:
        return _ineligible('items')
    price = _get(items[0], 'price')
    recurring = _get(price, 'recurring') or {}
    if _get(recurring, 'interval') != 'month' or int(_get(recurring, 'interval_count', 1) or 1) != 1:
        return _ineligible('not_monthly')
    amount = _get(price, 'unit_amount')
    currency = _get(price, 'currency')
    try:
        option = local_currency.billed_option_amount(price, _get(sub, 'currency'))
    except local_currency.OptionLookupFailed:
        return _ineligible('unavailable')
    if option is not None:
        # Billed through a currency option of the Price: show that amount, never the base USD one.
        amount, currency = option, _get(sub, 'currency')
    if not amount:
        return _ineligible('free_price')
    quantity = int(_get(items[0], 'quantity', 1) or 1)
    regular = int(amount) * quantity
    return RetentionOffer(
        eligible=True,
        reason='eligible',
        regular_amount=regular,
        discounted_amount=regular * (100 - PERCENT_OFF) // 100,
        currency=currency,
    )


def _resume_token(sub, revision: Optional[str]) -> str:
    snapshot = [sub['id'], revision, sub.get('cancel_at'), sub.get('canceled_at')]
    return hashlib.sha256(json.dumps(snapshot).encode()).hexdigest()


def get_offer(subscription_id: Optional[str], *, uid: Optional[str] = None, quoted: bool = False) -> RetentionOffer:
    """Never raises: a Stripe failure hides the offer instead of breaking the cancel flow."""
    if not subscription_id:
        return _ineligible('no_subscription')
    try:
        sub, customer = offer_redemption.retrieve_subscription(subscription_id)
        offer = evaluate(sub, customer)
        if offer.eligible and (sub.get('cancel_at_period_end') or sub.get('cancel_at')):
            if not quoted or uid is None:
                return _ineligible('quote_required')
            revision = users_db.stripe_renewal_state(uid).get('revision')
            return replace(offer, resume_token=_resume_token(sub, revision))
        return offer
    except Exception as exc:  # noqa: BLE001 - offer is optional
        logger.warning('retention offer lookup failed: %s', type(exc).__name__)
        return _ineligible('unavailable')


def _ensure_coupon() -> None:
    try:
        stripe.Coupon.retrieve(COUPON_ID)
    except stripe.InvalidRequestError:
        stripe.Coupon.create(
            id=COUPON_ID,
            percent_off=PERCENT_OFF,
            duration='repeating',
            duration_in_months=DURATION_MONTHS,
            name=f'Stay offer: {PERCENT_OFF}% off {DURATION_MONTHS} months',
        )


def accept(subscription_id: str, *, uid: str, resume_token: Optional[str] = None) -> RetentionOffer:
    """Claim the offer for this customer, then discount the subscription and keep it renewing.

    One redemption per Stripe customer, ever:
    - a per-customer lease serializes workers in the normal case;
    - the claim (customer metadata naming this subscription) uses a per-customer Stripe
      idempotency key, so even a worker that outlived its lease cannot claim for a second
      subscription (Stripe rejects the same key with different parameters);
    - a scheduled resume is registered against the displayed renewal revision. A cancellation
      seals that exact Stripe idempotency key before acknowledging. A discount without a resume
      never changes renewal and uses the original fixed subscription key.
    A retry after any partial failure finishes the same redemption. Raises ValueError(reason).
    """
    _, customer = offer_redemption.retrieve_subscription(subscription_id)
    customer_id = customer['id']
    token = offer_redemption.acquire_lock(customer_id)
    if not token:
        raise ValueError('in_progress')
    try:
        # Decide only on state read under the lease: a request that read before another worker
        # redeemed must see that redemption, not its stale copy.
        sub, customer = offer_redemption.retrieve_subscription(subscription_id, expected_customer=customer_id)
        claimed_by = _get(_get(customer, 'metadata') or {}, offer_redemption.STAY_CLAIM)
        if _has_cancel_offer(sub, customer) or (claimed_by and claimed_by != subscription_id):
            raise ValueError('already_used')
        applied = bool(_get(_get(sub, 'metadata') or {}, offer_redemption.STAY_APPLIED))
        if applied or _has_retention_coupon(sub):
            if not _has_retention_coupon(sub):
                raise ValueError('already_used')  # redeemed earlier and the discount has ended
            # Retry after a lost response: finish the bookkeeping, never reapply.
            if not claimed_by:
                offer_redemption.hold_lock(customer_id, token)
                offer_redemption.claim(customer_id, subscription_id, offer_redemption.STAY_CLAIM)
            # Never touch cancel_at_period_end here: a cancellation made after the redemption
            # belongs to the reader, and a late or repeated request must not undo it.
            if not applied:
                offer_redemption.hold_lock(customer_id, token)
                stripe.Subscription.modify(subscription_id, metadata={offer_redemption.STAY_APPLIED: '1'})
            return RetentionOffer(eligible=True, reason='already_applied')
        offer = evaluate(sub, customer)
        if not offer.eligible:
            raise ValueError(offer.reason)
        if sub.get('cancel_at_period_end') or sub.get('cancel_at'):
            revision = users_db.stripe_renewal_state(uid).get('revision')
            if resume_token != _resume_token(sub, revision):
                raise ValueError('renewal_changed')
        elif resume_token:
            raise ValueError('renewal_changed')
        if not claimed_by:
            offer_redemption.hold_lock(customer_id, token)
            offer_redemption.claim(
                customer_id, subscription_id, offer_redemption.STAY_CLAIM, scheduled_resume=bool(resume_token)
            )
        _ensure_coupon()
        offer_redemption.hold_lock(customer_id, token)
        if resume_token:
            current = stripe.Subscription.retrieve(subscription_id)
            if (
                not (current.get('cancel_at_period_end') or current.get('cancel_at'))
                or _resume_token(current, revision) != resume_token
            ):
                # Another worker may already have applied this exact stay.
                if not _get(current.get('metadata'), offer_redemption.STAY_APPLIED):
                    raise ValueError('renewal_changed')
                return offer
            if not users_db.reserve_stay_resume(uid, subscription_id, revision, resume_token):
                raise ValueError('renewal_changed')
        _apply(subscription_id, resume_key=f'stay-resume-{resume_token}' if resume_token else None)
        return offer
    finally:
        offer_redemption.release_lock(customer_id, token)


def _apply(subscription_id: str, *, resume_key: Optional[str]) -> None:
    """Discount the subscription and keep it renewing, at most once per subscription.

    All workers acting on the same confirmation use its key. After a failure, the subscription is re-read, and a discount that landed
    counts as success. A cached failure leaves nothing applied; the reader can retry later.
    """
    try:
        stripe.Subscription.modify(
            subscription_id,
            discounts=[{'coupon': COUPON_ID}],
            **({'cancel_at_period_end': False} if resume_key else {}),
            metadata={offer_redemption.STAY_APPLIED: '1'},
            idempotency_key=resume_key or f'retention-apply-{subscription_id}',
        )
        return
    except stripe.StripeError:
        sub = stripe.Subscription.retrieve(subscription_id, expand=['discounts'])
    if _has_retention_coupon(sub):
        return  # the write landed even though the response failed
    raise ValueError('unavailable')
