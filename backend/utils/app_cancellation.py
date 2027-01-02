"""Final provider evidence for cancelling every purchase of a marketplace app."""

from typing import Mapping

import stripe
from fastapi import HTTPException

from database import apps as apps_db
from utils import stripe as billing
from utils.billing_flags import creator_app_subscription_isolation_enabled

UNCONFIRMED = 'Could not confirm cancellation for all purchases. Please try again.'


def matches(sub: Mapping, sid: str, app_id: str, uid: str) -> bool:
    if not creator_app_subscription_isolation_enabled():
        return False
    labels = sub.get('metadata') or {}
    if sub.get('id') != sid or labels.get('app_id') != app_id or labels.get('uid') not in (uid, None, ''):
        return False
    try:
        owners = apps_db.paid_app_receipt_owners(app_id, sid)
    except Exception:
        return False
    return owners == [uid] or (not owners and labels.get('uid') == uid)


def _settled(sub: Mapping) -> bool:
    invoice = sub.get('latest_invoice')
    if invoice is not None:
        if not isinstance(invoice, Mapping) or invoice.get('status') not in {'paid', 'void'}:
            return False
    elif sub.get('status') not in {'trialing', 'incomplete_expired'} or 'latest_invoice' not in sub:
        return False
    # The latest invoice can be paid while an older renewal is still open.
    return not (
        stripe.Invoice.list(subscription=sub['id'], status='open', limit=1).data
        or stripe.Invoice.list(subscription=sub['id'], status='draft', limit=1).data
    )


def _check_prices(before: dict[str, Mapping], app_id: str, uid: str) -> None:
    products = set()
    for sub in before.values():
        items = (sub.get('items') or {}).get('data') or []
        product = (items[0].get('price') or {}).get('product') if len(items) == 1 else None
        if not isinstance(product, str) or not product:
            raise HTTPException(409, UNCONFIRMED)
        products.add(product)

    # Search is eventually consistent. Check the product's current and retired prices
    # directly, including purchases on another customer created by a payment link.
    for product in products:
        for price in stripe.Price.list(product=product, limit=100).auto_paging_iter():
            for sub in stripe.Subscription.list(price=price['id'], limit=100).auto_paging_iter():
                labels = sub.get('metadata') or {}
                if (
                    labels.get('uid') == uid
                    and labels.get('app_id') in (None, '', app_id)
                    and sub['id'] not in before
                    and sub.get('status') in billing.CANCELABLE_SUBSCRIPTION_STATUSES
                ):
                    raise HTTPException(409, UNCONFIRMED)


def confirmed_end(before: dict[str, Mapping], app_id: str, uid: str) -> int | None:
    """Return the last confirmed end, or None when all purchases have ended."""
    _check_prices(before, app_id, uid)
    last_end = None
    complete = True
    for sid, original in before.items():
        sub = stripe.Subscription.retrieve(sid, expand=['latest_invoice'])
        if not matches(sub, sid, app_id, uid) or not _settled(sub):
            complete = False
            continue
        if sub.get('status') in billing.TERMINAL_SUBSCRIPTION_STATUSES:
            continue
        end, fixed = sub.get('current_period_end'), sub.get('cancel_at')
        if sub.get('status') not in billing.CANCELABLE_SUBSCRIPTION_STATUSES or type(end) is not int or end <= 0:
            complete = False
            continue
        prior_end = original.get('current_period_end')
        if type(prior_end) is not int or end > prior_end:
            complete = False
            continue
        if fixed is not None:
            if type(fixed) is not int or not 0 < fixed <= end:
                complete = False
                continue
            end = fixed
        elif sub.get('cancel_at_period_end') is not True:
            complete = False
            continue
        last_end = max(last_end or end, end)
    if not complete:
        raise HTTPException(409, UNCONFIRMED)
    return last_end
