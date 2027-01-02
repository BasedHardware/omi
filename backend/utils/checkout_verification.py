"""Opt-in checkout only. An index, customer list or payment receipt is a lead, never proof of renewal."""

from contextlib import contextmanager
from contextvars import ContextVar
import logging
import re
import time
from typing import Any, Iterator, TypeGuard

import stripe

from config import prepaid_code_redeem
from config.plan_catalog import PAID_PLAN_TYPES, resolve_stripe_price_plan
from database import checkout_intents
from utils import stripe_uid_heal
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
_selection: ContextVar[dict[str, str] | None] = ContextVar('checkout_selection', default=None)


class AlreadySubscribed(Exception):
    pass


class ExistingPlan(AlreadySubscribed):
    """The existing plan is past the pending-sync window."""


@contextmanager
def request_scope() -> Iterator[None]:
    """Use one fresh rule for the linked-customer checks and the subsequent session builder."""
    token = _selection.set({})
    try:
        yield
    finally:
        _selection.reset(token)


def lane(uid: str) -> str:
    selection = _selection.get()
    if selection is not None and uid in selection:
        return selection[uid]
    try:
        result = checkout_intents.rollout(uid)
    except Exception as error:
        logger.warning('Checkout switch unavailable: %s', type(error).__name__)
        record_fallback(
            component='feature_flags',
            from_mode='checkout_guard',
            to_mode='legacy',
            reason='unavailable',
            outcome='degraded',
        )
        result = 'legacy'
    if selection is not None:
        selection[uid] = result
    return result


def verifying_checkout(uid: str) -> bool:
    return _selection.get() is not None and lane(uid) == 'verified'


def uncertain(source: str, reason: str = 'malformed_doc') -> None:
    record_fallback(component='webhook', from_mode=source, to_mode='checkout', reason=reason, outcome='degraded')


def valid_id(value: Any, prefix: str) -> TypeGuard[str]:
    return (
        isinstance(value, str)
        and value.startswith(prefix)
        and bool(re.fullmatch('[a-zA-Z0-9_]{1,255}', value[len(prefix) :]))
    )


def _owned(sub: Any, uid: str, customer: str) -> bool:
    metadata = sub.get('metadata') or {}
    return sub.get('customer') == customer and metadata.get('uid') == uid and not metadata.get('app_id')


def _billable_after_discount(sub: Any, item: Any) -> bool:
    """Leave stacked, opaque or permanently free discounts to the normal purchase flow."""
    discount = sub.get('discount')
    discounts = sub.get('discounts') or []
    if item.get('discounts') or len(discounts) > 1:
        return False
    if discounts:
        if isinstance(discounts[0], str):
            if not discount or discounts[0] != discount.get('id'):
                return False
        else:
            discount = discounts[0]
    if not discount:
        return True
    coupon = discount['coupon']
    if coupon.get('duration') in ('once', 'repeating'):
        return True
    if coupon.get('duration') != 'forever':
        return False
    if coupon.get('percent_off') is not None:
        return 0 < coupon['percent_off'] < 100
    price = item['price']
    return (
        bool(sub.get('currency'))
        and sub['currency'] == price.get('currency') == coupon.get('currency')
        and 0 < coupon['amount_off'] < price['unit_amount']
    )


def _current_plan(sub: Any) -> bool:
    """Require a paid catalog price, time left and a subscription still able to collect."""
    now = time.time()
    end = sub.get('current_period_end')
    start = sub.get('current_period_start')
    created = sub.get('created')
    if (
        type(end) is not int
        or type(start) is not int
        or type(created) is not int
        or not 0 < created <= start <= now < end
    ):
        return False
    if sub.get('status') == 'trialing' and (type(sub.get('trial_end')) is not int or sub['trial_end'] <= now):
        return False
    if (
        sub.get('status') not in (*stripe_uid_heal.LIVE_STATUSES, 'past_due')
        or (sub.get('cancel_at') is not None and not sub.get('cancel_at_period_end'))
        or sub.get('ended_at') is not None
        or sub.get('pause_collection') is not None
        or sub.get('collection_method') != 'charge_automatically'
        or prepaid_code_redeem.is_prepaid_subscription(sub)
    ):
        return False
    items = sub['items']['data']
    if len(items) != 1 or sub['items'].get('has_more'):
        return False
    price = items[0]['price']
    return (
        price.get('recurring', {}).get('interval') in ('month', 'year')
        and type(price.get('unit_amount')) is int
        and price['unit_amount'] > 0
        and type(items[0].get('quantity')) is int
        and items[0]['quantity'] == 1
        and resolve_stripe_price_plan(price['id']) in PAID_PLAN_TYPES
        and _billable_after_discount(sub, items[0])
    )


def verified_plan(uid: str, hit: Any, customer: str | None = None, *, ending: bool = False) -> Any:
    """Validate both identities before and after the direct read. One broken hit must not hide the next."""
    try:
        sid = hit if isinstance(hit, str) else hit.get('id')
        if customer is None and not isinstance(hit, str):
            customer = hit.get('customer')
        if not valid_id(sid, 'sub_') or not valid_id(customer, 'cus_'):
            uncertain('checkout_plan')
            return None
        if not isinstance(hit, str):
            if (hit.get('metadata') or {}).get('app_id') or hit.get('status') in ('canceled', 'incomplete_expired'):
                return None
            if ending and hit.get('cancel_at_period_end') is not True:
                return None
            if not _owned(hit, uid, customer):
                uncertain('checkout_plan')
                return None
        live = stripe.Subscription.retrieve(sid)
        if live.get('id') != sid or not _owned(live, uid, customer):
            uncertain('checkout_plan')
            return None
        if live.get('status') in ('canceled', 'incomplete_expired'):
            return None
        scheduled = live.get('cancel_at_period_end')
        if type(scheduled) is not bool:
            uncertain('checkout_plan')
        elif scheduled == ending:
            if _current_plan(live) and (not ending or live.get('status') == 'active'):
                return live
            uncertain('checkout_plan')
    except Exception:
        uncertain('checkout_plan', 'unavailable')
    return None


def linked_plans(uid: str, customer: str, *, ending: bool = False) -> Iterator[Any]:
    """The older linked-customer lag and cancellation checks run before the Checkout builder."""
    try:
        page = stripe.Subscription.list(customer=customer, status='active' if ending else 'all', limit=100)
        for hit in page.auto_paging_iter() if hasattr(page, 'auto_paging_iter') else page.data:
            live = verified_plan(uid, hit, customer, ending=ending)
            if live is not None:
                yield live
    except Exception:
        uncertain('checkout_customer', 'unavailable')


def prevents_reactivation(uid: str, customer: str | None) -> bool:
    """Reactivating an ending plan can duplicate an existing renewal without opening Checkout."""
    if not verifying_checkout(uid):
        return False
    if valid_id(customer, 'cus_') and any(linked_plans(uid, customer)):
        return True
    try:
        check_owner(uid)
    except AlreadySubscribed:
        return True
    return False


def check_owner(uid: str) -> None:
    try:
        for hit in stripe_uid_heal.search_hits(uid, all_pages=True):
            live = verified_plan(uid, hit)
            if live is not None:
                if live['created'] >= time.time() - 86400:
                    raise AlreadySubscribed
                raise ExistingPlan
    except AlreadySubscribed:
        raise
    except Exception:
        uncertain('checkout_search', 'unavailable')
