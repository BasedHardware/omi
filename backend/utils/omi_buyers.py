"""Did this account buy an Omi? A yes/no from our own copy of the shop's paid orders, never a Shopify call.

Used by the hard/soft onboarding paywall test (``utils.onboarding_paywall_tests``): its rule payload key
``"buyers": "open"`` is the only switch. Without it the webhooks below store nothing and nobody is looked up.

The copy (``database.shopify_omi_orders``) holds keyed hashes, a count and a time. The key is
``ENCRYPTION_SECRET``, so neither an email nor an order id can be tested against it without that secret.
It is filled by the Shopify order webhooks (``utils.shopify_prepaid_grants``, any mode but ``off``) while the
switch is on, and by ``scripts/backfill_omi_buyers.py`` for the orders before that.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from firebase_admin import auth as firebase_auth

from database import shopify_omi_orders as orders_db
from database.auth import get_verified_emails
from utils import omi_flags, onboarding_paywall_tests
from utils.encryption import ENCRYPTION_SECRET
from utils.observability.fallback import record_fallback
from utils.other.request_deadline import (
    RequestDeadlineExceeded,
    call_within_request_deadline,
    reset_request_deadline,
    set_request_deadline,
)

logger = logging.getLogger(__name__)

# Omi, and Omi Gift Bundle (an Omi with 12 months of Omi Pro). Titles are not used: the shop has sold the
# same product under others. The SKU covers lines Shopify stores without a product, such as Amazon orders.
OMI_PRODUCT_IDS = frozenset({'9958811042084', '15360500465956'})
OMI_SKUS = frozenset({'omi', 'omi-gift-bundle'})
PAID_STATUSES = frozenset({'paid', 'partially_refunded'})
LOOKUP_SECONDS = 0.3


def _key(kind: str, value: str) -> str:
    return hmac.new(ENCRYPTION_SECRET, f'omi-buyers:{kind}:{value}'.encode('utf-8'), hashlib.sha256).hexdigest()


def buyer_key(email: str) -> str:
    return _key('email', email.strip().lower())


def order_key(order_id: object) -> str:
    return _key('order', str(order_id))


def is_omi(product_id: object, sku: object) -> bool:
    return str(product_id) in OMI_PRODUCT_IDS or (isinstance(sku, str) and sku.strip().lower() in OMI_SKUS)


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def order_units(order: Mapping[str, Any]) -> int:
    """Omi devices left in a webhook's order: 0 unless it is paid, not cancelled and not a test order."""
    if order.get('test') or order.get('cancelled_at') or order.get('financial_status') not in PAID_STATUSES:
        return 0
    return sum(
        _count(item.get('current_quantity', item.get('quantity')))
        for item in order.get('line_items') or []
        if isinstance(item, dict) and is_omi(item.get('product_id'), item.get('sku'))
    )


def _refunded_units(refund: Mapping[str, Any]) -> int:
    units = 0
    for entry in refund.get('refund_line_items') or []:
        item = entry.get('line_item') if isinstance(entry, dict) else None
        if isinstance(item, dict) and is_omi(item.get('product_id'), item.get('sku')):
            units += _count(entry.get('quantity'))
    return units


def _time(value: object) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) and value else None
    return parsed if parsed and parsed.tzinfo else datetime.now(timezone.utc)


def _collecting() -> bool:
    """The test's switch, read from the rule itself: a webhook has no account to evaluate it for."""
    rule = omi_flags.snapshot().rules.get(onboarding_paywall_tests.HARD_POSITION_FLAG_KEY)
    return rule is not None and onboarding_paywall_tests.buyers_open(rule.payload)


def _fell_back(from_mode: str, to_mode: str, error: Exception) -> None:
    # The error's type only: its text could carry an account or an order.
    record_fallback(
        component='other',
        from_mode=from_mode,
        to_mode=to_mode,
        reason='timeout' if isinstance(error, RequestDeadlineExceeded) else 'other',
        outcome='degraded',
        log=logger,
        failure_subtype=type(error).__name__,
    )


def note_order(order: Mapping[str, Any], email: Optional[str]) -> None:
    """Keep a verified order webhook's count. A failure never fails the webhook: the backfill repairs it."""
    try:
        if _collecting() and email:
            row = orders_db.OmiOrder(
                order=order_key(order['id']),
                buyer=buyer_key(email),
                units=order_units(order),
                at=_time(order.get('updated_at')),
            )
            orders_db.record([row])
    except Exception as error:
        _fell_back('omi_buyer_webhook', 'not_recorded', error)


def note_refund(refund: Mapping[str, Any]) -> None:
    """Take the devices of a verified ``refunds/create`` webhook off its order. A refund of money alone
    names no line, so only the backfill sees it."""
    try:
        units = _refunded_units(refund)
        if units and _collecting():
            orders_db.take_back(order_key(refund['order_id']), units, _time(refund.get('created_at')))
    except Exception as error:
        _fell_back('omi_buyer_webhook', 'not_recorded', error)


def _lookup(uid: str) -> bool:
    keys = [buyer_key(email) for email in get_verified_emails(uid)]
    return orders_db.has_omi(keys, timeout=LOOKUP_SECONDS)


def bought_omi(uid: str) -> bool:
    """True when a verified sign-in email of ``uid`` paid for an Omi and still has it. A lookup that fails or
    takes longer than ``LOOKUP_SECONDS`` is "no", counted as a fallback."""
    token = set_request_deadline(LOOKUP_SECONDS)
    try:
        return call_within_request_deadline(_lookup, uid)
    except Exception as error:
        _fell_back('omi_buyer_lookup', 'not_a_buyer', error)
        return False
    finally:
        reset_request_deadline(token)


def erase_account(uid: str) -> int:
    """Account deletion, before the sign-in record goes: its emails are the only link to these rows."""
    try:
        emails = get_verified_emails(uid)
    except firebase_auth.UserNotFoundError:
        return 0  # an earlier attempt of this wipe got past this step
    return orders_db.erase([buyer_key(email) for email in emails])
