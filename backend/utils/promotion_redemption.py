"""Redeem a promotion code onto the caller's existing subscription.

Stripe checks a promotion code's minimum amount against what is due today, which is
zero during a free trial, so a code with a minimum can never be entered at a trial
checkout. Stripe also refuses such codes on subscription updates. Omi checks the
code's restrictions against the plan price itself and attaches the code's coupon to
the subscription, so the discount lands on the first invoice after the trial.
"""

import logging
import time
from typing import Optional

import stripe

from config import prepaid_code_redeem
from database import promotion_redemptions as redemptions_db
from database import users as users_db
from utils import local_currency, monthly_coupon, subscription_mutation
from utils import stripe as stripe_utils
from utils.log_sanitizer import sanitize

logger = logging.getLogger(__name__)

REDEEMABLE_STATUSES = ('trialing', 'active')


class RedemptionError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _invalid() -> RedemptionError:
    return RedemptionError(400, 'Invalid or expired code.')


def _find_promotion_code(code: str) -> dict:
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


def redeem_promotion_code(uid: str, code: str) -> dict:
    code = code.strip()
    if not code:
        raise _invalid()

    current = users_db.get_user_subscription(uid)
    subscription_id: Optional[str] = current.stripe_subscription_id if current else None
    if not subscription_id:
        raise RedemptionError(400, 'Start your plan first, then redeem your code.')

    try:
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

    promo = _find_promotion_code(code)
    coupon = stripe.Coupon.retrieve(_coupon_id(promo), expand=['applies_to']).to_dict()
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

    try:
        stripe.PromotionCode.modify(
            promo['id'],
            active=False,
            metadata={'redeemed_by_uid': uid, 'redeemed_subscription_id': subscription_id},
        )
        updated = stripe.Subscription.modify(
            subscription_id,
            discounts=[{'coupon': coupon['id']}],
            metadata={'redeemed_promotion_code_id': promo['id']},
        ).to_dict()
    except Exception as e:
        logger.error(f"Promotion code redemption failed for {uid}: {sanitize(str(e))}")
        _undo_claim(promo['id'])
        if isinstance(e, stripe.StripeError):
            raise RedemptionError(400, 'Could not apply this code. Please try again.') from e
        raise

    if attribution:
        try:
            merged = stripe_utils.merge_promotion_attribution(subscription.get('metadata') or {}, attribution)
            attribution_metadata = {
                key: merged[key] for key in stripe_utils.PROMOTION_ATTRIBUTION_METADATA_KEYS if key in merged
            }
            stripe.Subscription.modify(subscription_id, metadata=attribution_metadata)
        except Exception:
            # Optional provenance must never undo an already applied code benefit.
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


def _undo_claim(promotion_code_id: str) -> None:
    try:
        stripe.PromotionCode.modify(promotion_code_id, active=True)
    except Exception as e:
        logger.error(f"Could not reactivate promotion code {promotion_code_id}: {sanitize(str(e))}")
        return
    redemptions_db.release(promotion_code_id)
