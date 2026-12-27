"""Redeem a promotion code onto the caller's existing subscription.

Stripe checks a promotion code's minimum amount against what is due today, which is
zero during a free trial, so a code with a minimum can never be entered at a trial
checkout. Stripe also refuses such codes on subscription updates. Omi checks the
code's restrictions against the plan price itself and attaches the code's coupon to
the subscription (or to the current phase of its attached one-phase SubscriptionSchedule), so
the discount lands on the next invoice and the single-use code is deactivated only
after Stripe confirms the discount is attached.
"""

import logging
import time
from typing import Any, Mapping, Optional, cast

import stripe

from config import prepaid_code_redeem
from database import promotion_redemptions as redemptions_db
from database import users as users_db
from utils import local_currency, monthly_coupon, prepaid_code_redemption, subscription_mutation
from utils import stripe as stripe_utils
from utils import subscription_schedule_discounts as schedule_discounts
from utils.log_sanitizer import sanitize
from utils.observability.fallback import record_fallback
from utils.promotion_lookup import typed_code_lookup

logger = logging.getLogger(__name__)

REDEEMABLE_STATUSES = ('trialing', 'active')
ACTIVE_SCHEDULE_STATUSES = schedule_discounts.ACTIVE_SCHEDULE_STATUSES
SCHEDULED_CHANGE_REFUSAL = (
    'This code cannot be applied while a plan change is scheduled. Use it after your new plan starts.'
)


class RedemptionError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _invalid() -> RedemptionError:
    return RedemptionError(400, 'Invalid or expired code.')


def _find_promotion_code(code: str) -> dict:
    with typed_code_lookup():
        promos = stripe.PromotionCode.list(code=code, active=True, limit=1, expand=['data.coupon']).data
    if not promos:
        raise _invalid()
    promo = promos[0].to_dict()
    max_redemptions = promo.get('max_redemptions')
    if max_redemptions is not None and promo.get('times_redeemed', 0) >= max_redemptions:
        raise _invalid()
    expires_at = promo.get('expires_at')
    if expires_at and expires_at <= time.time():
        raise _invalid()
    return promo


def _coupon_id(promo: dict) -> str:
    coupon = promo.get('coupon') or (promo.get('promotion') or {}).get('coupon')
    coupon_id = coupon.get('id') if isinstance(coupon, dict) else coupon
    if not isinstance(coupon_id, str):
        raise _invalid()
    return coupon_id


def _leaves_monthly_pro(subscription: dict) -> bool:
    """A plan change may already be scheduled when the buyer redeems a code."""
    if not subscription.get('schedule'):
        return False
    schedule = stripe.SubscriptionSchedule.retrieve(subscription['schedule'], expand=['phases.items.price'])
    now = time.time()
    return any(
        not monthly_coupon.is_monthly_pro(item['price'])
        for phase in schedule['phases']
        if phase['start_date'] > now
        for item in phase['items']
    )


def _check_eligible(promo: dict, coupon: dict, subscription: dict) -> None:
    items = subscription['items']['data']
    if len(items) != 1:
        raise RedemptionError(400, 'This code cannot be applied to your plan.')
    price = items[0]['price']
    product = price['product'] if isinstance(price['product'], str) else price['product']['id']

    if not coupon.get('valid'):
        raise _invalid()
    applies_to = (coupon.get('applies_to') or {}).get('products')
    if applies_to and product not in applies_to:
        raise RedemptionError(400, 'This code is for a different plan.')

    if coupon.get('id') in monthly_coupon.MONTHLY_ONLY:
        if not monthly_coupon.is_monthly_pro(price) or _leaves_monthly_pro(subscription):
            raise RedemptionError(400, monthly_coupon.WRONG_PLAN)

    restrictions = promo.get('restrictions') or {}
    currency = subscription.get('currency')
    try:
        option = local_currency.billed_option_amount(price, currency)
    except local_currency.OptionLookupFailed as error:
        raise RedemptionError(503, 'Could not verify your plan. Please try again.') from error
    if option is not None and isinstance(currency, str):
        _check_local_currency_eligible(restrictions, coupon, price, currency, option)
    else:
        minimum = restrictions.get('minimum_amount')
        if minimum:
            if (
                restrictions.get('minimum_amount_currency') != price['currency']
                or (price.get('unit_amount') or 0) < minimum
            ):
                raise RedemptionError(400, 'This code is for a different plan.')
    if promo.get('customer') and promo['customer'] != subscription['customer']:
        raise _invalid()
    if restrictions.get('first_time_transaction') and subscription['status'] != 'trialing':
        raise RedemptionError(400, 'This code is only for new subscriptions.')


def _check_local_currency_eligible(restrictions: dict, coupon: dict, price: dict, currency: str, amount: int) -> None:
    """A subscription billed through a currency option of its Price (``amount`` in ``currency``).

    Minimum: stated in the subscription currency (directly or in the restriction's
    currency_options) it is compared with ``amount``. A minimum stated only in the Price's
    own currency (the USD-only bundle and prepaid codes) is compared with the same Price's
    base amount: it is the same plan, so a code that qualifies for it in USD qualifies here
    and the buyer is not charged at trial end because the code was refused. A minimum in any
    other currency is refused. A fixed amount-off coupon needs an amount in ``currency``
    (Stripe cannot apply a USD amount to this subscription); percent-off codes always apply.
    """
    minimum = restrictions.get('minimum_amount')
    if minimum:
        local = ((restrictions.get('currency_options') or {}).get(currency) or {}).get('minimum_amount')
        if restrictions.get('minimum_amount_currency') == currency:
            qualifies = amount >= minimum
        elif isinstance(local, int):
            qualifies = amount >= local
        elif restrictions.get('minimum_amount_currency') == price.get('currency'):
            qualifies = (price.get('unit_amount') or 0) >= minimum
        else:
            qualifies = False
        if not qualifies:
            raise RedemptionError(400, 'This code is for a different plan.')
    if coupon.get('amount_off') and coupon.get('currency') != currency:
        if not ((coupon.get('currency_options') or {}).get(currency) or {}).get('amount_off'):
            raise RedemptionError(400, 'This code is for a different plan.')


def _load_active_schedule(subscription: Mapping) -> Optional[tuple[str, str, list[dict], int]]:
    """Return ``(schedule_id, schedule_status, active_phases, target_index)`` for a schedule-managed subscription.

    Only an ``active`` 1-phase schedule is redeemable (target phase 0, the current phase). A schedule
    with an unstarted phase (``not_started``, or ``active`` with an upcoming phase such as
    monthly -> annual) fails closed with 409: a coupon on a future phase is invisible to the
    subscription's own discount, so prepaid-year cancel protection could not see it.
    """
    schedule_ref = subscription.get('schedule')
    schedule_id = schedule_ref.get('id') if isinstance(schedule_ref, Mapping) else schedule_ref
    if not isinstance(schedule_id, str) or not schedule_id:
        return None
    schedule = stripe.SubscriptionSchedule.retrieve(schedule_id).to_dict()
    status = schedule.get('status')
    if status not in ACTIVE_SCHEDULE_STATUSES:
        return None
    active_phases = schedule_discounts.active_schedule_phases(schedule)
    if not active_phases:
        return None
    if any(schedule_discounts.phase_has_discount(phase) for phase in active_phases):
        raise RedemptionError(409, 'A discount is already applied to your plan.')
    if status == 'not_started' or len(active_phases) > 1:
        raise RedemptionError(409, SCHEDULED_CHANGE_REFUSAL)
    return schedule_id, status, active_phases, 0


def _eligibility_subscription_for_phase(subscription: dict, phase: Mapping) -> dict:
    """Build the subscription view ``_check_eligible`` validates when targeting a scheduled phase."""
    phase_items = [item for item in (phase.get('items') or []) if isinstance(item, Mapping)]
    if len(phase_items) != 1:
        raise RedemptionError(400, 'This code cannot be applied to your plan.')
    raw_price = phase_items[0].get('price')
    if isinstance(raw_price, Mapping) and raw_price.get('product') is not None:
        price = dict(raw_price)
    else:
        price_id = raw_price.get('id') if isinstance(raw_price, Mapping) else raw_price
        if not isinstance(price_id, str) or not price_id:
            raise RedemptionError(400, 'This code cannot be applied to your plan.')
        current_items = (subscription.get('items') or {}).get('data') or []
        current_price = current_items[0].get('price') if len(current_items) == 1 else None
        if isinstance(current_price, Mapping) and current_price.get('id') == price_id:
            price = dict(current_price)
        else:
            price = stripe.Price.retrieve(price_id).to_dict()
    return {
        **subscription,
        'currency': phase.get('currency') or subscription.get('currency'),
        'items': {'data': [{'price': price}]},
    }


def _recheck_coupon_landed(
    *,
    subscription_id: str,
    schedule_target: Optional[tuple[str, str, list[dict], int]],
    coupon_id: str,
) -> Optional[tuple[bool, Optional[dict]]]:
    """Re-read Stripe after an indeterminate write error.

    Returns ``(True, live_sub_or_None)`` if the coupon actually landed in Stripe,
    ``(False, None)`` if Stripe confirms the coupon did not land, or ``None`` if
    Stripe could not be read (caller must keep the Firestore claim locked).
    """
    try:
        if schedule_target is not None:
            schedule_id, schedule_status, _, target_index = schedule_target
            live_schedule = stripe.SubscriptionSchedule.retrieve(schedule_id).to_dict()
            live_phases = schedule_discounts.active_schedule_phases(live_schedule)
            landed = len(live_phases) > target_index and schedule_discounts.phase_contains_coupon(
                live_phases[target_index],
                coupon_id,
                allow_existing_discount=(target_index == 0 and schedule_status == 'active'),
            )
            return landed, None
        live_sub = stripe.Subscription.retrieve(subscription_id).to_dict()
        return schedule_discounts.subscription_has_coupon(live_sub, coupon_id), live_sub
    except Exception as err:
        logger.error(f"Could not verify Stripe state after indeterminate redemption error: {sanitize(str(err))}")
        return None


def _deactivate_promotion_code(promotion_code_id: str, *, uid: str, subscription_id: str) -> None:
    """Deactivate the promotion code after its coupon is attached. Retries once on transient error."""
    last_error: Optional[Exception] = None
    for attempt in range(2):
        try:
            stripe.PromotionCode.modify(
                promotion_code_id,
                active=False,
                metadata={'redeemed_by_uid': uid, 'redeemed_subscription_id': subscription_id},
            )
            return
        except Exception as e:
            last_error = e
            if attempt == 0:
                logger.warning(
                    f"Retrying promotion code deactivation for {promotion_code_id} on {subscription_id}: "
                    f"{sanitize(str(e))}"
                )
    record_fallback(
        component='other',
        from_mode='stripe_promo_deactivate',
        to_mode='keep_attached_discount',
        reason='unavailable',
        outcome='degraded',
        log=logger,
    )
    logger.error(
        f"Failed to deactivate promotion code {promotion_code_id} after attaching coupon to {subscription_id}: "
        f"{sanitize(str(last_error))}"
    )


def _prepaid_on_trial(uid: str, code: str, subscription_id: str) -> Optional[dict]:
    """The existing-plan form also accepts bundle codes. Never leave one on a renewing trial."""
    if not subscription_mutation.trial_overlap_enabled(uid) or not prepaid_code_redeem.enabled_for(uid):
        return None
    sub = stripe.Subscription.retrieve(subscription_id)
    if sub.get('status') != 'trialing' and not prepaid_code_redeem.is_prepaid_subscription(sub):
        return None
    try:
        prepaid_code_redemption.redeem_locked(uid, code, subscription_id)
    except prepaid_code_redemption.PrepaidCodeError as error:
        if error.reason == prepaid_code_redemption.MONTHLY_ONLY:
            raise RedemptionError(400, monthly_coupon.WRONG_PLAN) from error
        if error.reason == prepaid_code_redemption.NOT_PREPAID:
            return None
        raise RedemptionError(
            error.status_code, 'Could not apply this prepaid code. Please check your plan.'
        ) from error
    return {'status': 'applied', 'applies_at': int(time.time())}


def redeem_promotion_code(uid: str, code: str) -> dict:
    code = code.strip()
    if not code:
        raise _invalid()

    current = users_db.get_user_subscription(uid)
    subscription_id: Optional[str] = current.stripe_subscription_id if current else None
    if not subscription_id:
        raise RedemptionError(400, 'Start your plan first, then redeem your code.')

    try:
        with subscription_mutation.claim_lock(uid):
            prepaid = _prepaid_on_trial(uid, code, subscription_id)
            if prepaid:
                return prepaid
            with subscription_mutation.exclusive(subscription_id):
                return _redeem_on_subscription(uid, code, subscription_id)
    except subscription_mutation.Unavailable as error:
        raise RedemptionError(503, str(error)) from error


def _redeem_on_subscription(uid: str, code: str, subscription_id: str) -> dict:
    subscription = stripe.Subscription.retrieve(subscription_id).to_dict()
    if subscription.get('status') not in REDEEMABLE_STATUSES or subscription.get('cancel_at_period_end'):
        raise RedemptionError(400, 'Start your plan first, then redeem your code.')
    if (subscription.get('metadata') or {}).get('uid') not in (None, uid):
        raise RedemptionError(400, 'Start your plan first, then redeem your code.')
    if subscription.get('discounts') or subscription.get('discount'):
        raise RedemptionError(409, 'A discount is already applied to your plan.')
    # A prepaid plan made with a "once" code has no discount left after its first invoice.
    if prepaid_code_redeem.is_prepaid_subscription(subscription):
        raise RedemptionError(409, 'Your prepaid plan already covers this period. Use this code after it ends.')

    schedule_target = _load_active_schedule(subscription)

    promo = _find_promotion_code(code)
    coupon = stripe.Coupon.retrieve(_coupon_id(promo), expand=['applies_to']).to_dict()
    if schedule_target is not None:
        _, _, active_phases, target_index = schedule_target
        eligibility_sub = _eligibility_subscription_for_phase(subscription, active_phases[target_index])
        _check_eligible(promo, coupon, eligibility_sub)
    else:
        _check_eligible(promo, coupon, subscription)

    attribution = stripe_utils.promotion_code_attribution(promo)
    if not redemptions_db.claim(
        promo['id'],
        uid=uid,
        subscription_id=subscription_id,
        coupon_id=coupon['id'],
        attribution=attribution,
    ):
        raise RedemptionError(409, 'This code has already been used.')

    # Attach the discount in Stripe BEFORE deactivating the promotion code so a failed Stripe
    # write can never leave the promotion code deactivated with no discount attached.
    updated: dict = subscription
    try:
        if schedule_target is not None:
            # Two codes redeemed at the same instant cannot both write a phase snapshot: redeem_promotion_code
            # holds subscription_mutation.exclusive(subscription_id) around this whole read-modify-write.
            schedule_id, schedule_status, active_phases, target_index = schedule_target
            serialized_phases = [
                schedule_discounts.serialize_schedule_phase(
                    phase,
                    is_first=(idx == 0),
                    coupon_id=coupon['id'] if idx == target_index else None,
                )
                for idx, phase in enumerate(active_phases)
            ]
            updated_schedule = stripe.SubscriptionSchedule.modify(
                schedule_id,
                phases=cast(Any, serialized_phases),
            ).to_dict()
            updated_phases = schedule_discounts.active_schedule_phases(updated_schedule)
            if len(updated_phases) <= target_index or not schedule_discounts.phase_contains_coupon(
                updated_phases[target_index],
                coupon['id'],
                allow_existing_discount=(target_index == 0 and schedule_status == 'active'),
            ):
                raise RedemptionError(502, 'Could not apply this code. Please try again.')
        else:
            updated = stripe.Subscription.modify(
                subscription_id,
                discounts=[{'coupon': coupon['id']}],
                metadata={'redeemed_promotion_code_id': promo['id']},
            ).to_dict()
            if not schedule_discounts.subscription_has_coupon(updated, coupon['id']):
                raise RedemptionError(502, 'Could not apply this code. Please try again.')
    except Exception as e:
        logger.error(f"Promotion code redemption failed for {uid}: {sanitize(str(e))}")
        if isinstance(e, stripe.InvalidRequestError):
            # Definitive Stripe rejection: no mutation occurred, safe to release the claim.
            redemptions_db.release(promo['id'])
            raise RedemptionError(400, 'Could not apply this code. Please try again.') from e

        # Indeterminate error (network/timeout/5xx/missing readback): confirm with Stripe before
        # releasing the claim so an already-attached discount can never be double-redeemed.
        recheck = _recheck_coupon_landed(
            subscription_id=subscription_id,
            schedule_target=schedule_target,
            coupon_id=coupon['id'],
        )
        if recheck is not None and recheck[0]:
            if recheck[1] is not None:
                updated = recheck[1]
            logger.warning(
                f"Promotion code {promo['id']} confirmed attached to {subscription_id} on recheck after error"
            )
        else:
            if recheck is not None and not recheck[0]:
                redemptions_db.release(promo['id'])
            if isinstance(e, RedemptionError):
                raise
            if isinstance(e, stripe.StripeError):
                raise RedemptionError(502, 'Could not apply this code. Please try again.') from e
            raise

    _deactivate_promotion_code(promo['id'], uid=uid, subscription_id=subscription_id)

    if schedule_target is not None:
        metadata_update = {'redeemed_promotion_code_id': promo['id']}
        if attribution:
            merged = stripe_utils.merge_promotion_attribution(subscription.get('metadata') or {}, attribution)
            metadata_update.update(
                {k: v for k, v in merged.items() if k in stripe_utils.PROMOTION_ATTRIBUTION_METADATA_KEYS}
            )
        try:
            stripe.Subscription.modify(subscription_id, metadata=metadata_update)
        except Exception:
            logger.warning(f"Optional redemption metadata update failed for {subscription_id}")
    elif attribution:
        try:
            merged = stripe_utils.merge_promotion_attribution(subscription.get('metadata') or {}, attribution)
            stripe.Subscription.modify(
                subscription_id,
                metadata={k: v for k, v in merged.items() if k in stripe_utils.PROMOTION_ATTRIBUTION_METADATA_KEYS},
            )
        except Exception:
            logger.warning('Optional promotion attribution update failed')

    logger.info(f"Redeemed promotion code {promo['id']} onto {subscription_id} for {uid}")
    if updated.get('status') == 'trialing':
        applies_at = updated.get('trial_end')
    else:
        applies_at = updated.get('current_period_end') or updated['items']['data'][0].get('current_period_end')
    return {
        'status': 'applied',
        'percent_off': coupon.get('percent_off'),
        'amount_off': coupon.get('amount_off'),
        'currency': coupon.get('currency'),
        'applies_at': applies_at,
    }
