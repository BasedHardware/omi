"""Ask once before a new Stripe Checkout when the account already paid for a Shopify Pro year it seems not to have used.

The rule and the switch live in ``config/prepaid_order_ask.py``. This module does the reads: the account's email
(Firebase), its fully paid Shopify orders (Admin API, read-only), its Stripe subscriptions (search by uid), and a
24 h Redis marker. A wrong match costs one extra tap, never a sale: a lookup that fails or takes longer than
``LOOKUP_TIMEOUT_SECONDS`` lets the purchase through and is counted (metric plus ``record_fallback``).

Read-only: this never writes to Stripe or Shopify. Order numbers and emails are never logged.
"""

import logging
import os
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Optional

import httpx
import stripe
from prometheus_client import Counter

from config import prepaid_order_ask as ask_config
from database import auth as auth_db
from database import prepaid_order_ask as asked_db
from utils import stripe as stripe_utils
from utils.executors import ExecutorSaturatedError, prepaid_order_ask_executor
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

CHECKS = Counter(
    'omi_checkout_prepaid_ask_total',
    'Prepaid-year ask before a new Stripe Checkout, by outcome',
    ['outcome'],
)

SHOPIFY_API_VERSION = '2026-10'
# Each call's own wait. The request stops waiting at LOOKUP_TIMEOUT_SECONDS; these only free the worker.
_CALL_TIMEOUT_SECONDS = 3.0
_ORDERS_QUERY = (
    'query($q: String!) { orders(first: 20, query: $q, sortKey: CREATED_AT, reverse: true) { nodes {'
    ' name email createdAt cancelledAt displayFinancialStatus'
    ' lineItems(first: 20) { nodes { title requiresShipping currentQuantity'
    ' discountedTotalSet { shopMoney { amount } } } } } } }'
)


class LookupFailed(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Lookup:
    outcome: str  # asked_before, no_email, no_paid_year (none paid or none a day old), code_used, unused
    order_name: str = ''
    email_verified: bool = False


def _shopify_settings() -> tuple[str, str]:
    store = os.getenv('SHOPIFY_STORE_DOMAIN', '').strip().removeprefix('https://').rstrip('/')
    token = os.getenv('SHOPIFY_ORDERS_READ_TOKEN', '').strip()
    if not store or not token:
        raise LookupFailed('unconfigured')
    return store, token


@lru_cache(maxsize=1)
def _http_client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(_CALL_TIMEOUT_SECONDS))


@lru_cache(maxsize=2)
def _stripe_client(api_key: str) -> stripe.StripeClient:
    return stripe.StripeClient(
        api_key, max_network_retries=0, http_client=stripe.RequestsClient(timeout=_CALL_TIMEOUT_SECONDS)
    )


def _shopify_orders(email: str) -> list[dict]:
    if '"' in email or '\\' in email:
        return []
    store, token = _shopify_settings()
    try:
        response = _http_client().post(
            f'https://{store}/admin/api/{SHOPIFY_API_VERSION}/graphql.json',
            headers={'X-Shopify-Access-Token': token, 'Content-Type': 'application/json'},
            json={'query': _ORDERS_QUERY, 'variables': {'q': f'email:"{email}"'}},
        )
    except httpx.TimeoutException as error:
        raise LookupFailed('timeout') from error
    except httpx.HTTPError as error:
        raise LookupFailed('transport_error') from error
    if response.status_code != 200:
        raise LookupFailed('http_error')
    try:
        body = response.json()
        if body.get('errors'):
            raise LookupFailed('http_error')
        nodes = body['data']['orders']['nodes']
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise LookupFailed('malformed') from error
    return [node for node in nodes if isinstance(node, dict)]


def _stripe_subscriptions(uid: str) -> list[dict]:
    """Every subscription of this account, any status and any Stripe customer (Support grants may sit on another)."""
    api_key = stripe.api_key or os.getenv('STRIPE_API_KEY')
    if not api_key:
        raise LookupFailed('unconfigured')
    escaped = uid.replace('\\', '\\\\').replace("'", "\\'")
    try:
        page = _stripe_client(api_key).subscriptions.search(
            params={'query': f"metadata['uid']:'{escaped}'", 'limit': 100, 'expand': ['data.discounts']}
        )
    except stripe.StripeError as error:
        raise LookupFailed('unavailable') from error
    return [subscription.to_dict() for subscription in page.data]


def _lookup(uid: str) -> Lookup:
    if asked_db.asked(uid):
        return Lookup('asked_before')
    email, email_verified = auth_db.get_email_and_verified(uid)
    if not email:
        return Lookup('no_email')
    orders = _shopify_orders(email)
    now = datetime.now(timezone.utc)
    if not ask_config.paid_year_orders(orders, email, now):
        return Lookup('no_paid_year')
    order_name = ask_config.unused_order(orders, _stripe_subscriptions(uid), email, now)
    if not order_name:
        return Lookup('code_used')
    return Lookup('unused', order_name, email_verified)


def _fail_open(uid: str, reason: str) -> None:
    CHECKS.labels(outcome='failed_open').inc()
    logger.warning(f'prepaid order ask let checkout through uid={uid} reason={reason}')
    record_fallback(
        component='checkout_prepaid_ask',
        from_mode='lookup',
        to_mode='allow_purchase',
        reason=reason,
        outcome='degraded',
        log=logger,
    )


def checkout_refusal(uid: str, *, promotion: Any = None) -> Optional[dict[str, str]]:
    """The 400 body (``detail`` and ``code``) that refuses this new Checkout once, or None to let it through. Never
    raises. Off (the default) does no lookup at all. A prepaid-year code typed into this Checkout (``promotion``, the
    resolved PromotionCode) is the code being used.
    """
    if not ask_config.owner_admitted(uid):
        return None
    if promotion is not None and ask_config.is_prepaid_year_coupon(stripe_utils.promotion_code_coupon_id(promotion)):
        CHECKS.labels(outcome='using_code').inc()
        return None
    try:
        future = prepaid_order_ask_executor.submit(_lookup, uid)
    except ExecutorSaturatedError:
        _fail_open(uid, 'capacity_full')
        return None
    try:
        found = future.result(timeout=ask_config.LOOKUP_TIMEOUT_SECONDS)
    except FutureTimeoutError:
        future.cancel()
        _fail_open(uid, 'timeout')
        return None
    except LookupFailed as error:
        _fail_open(uid, error.reason)
        return None
    except Exception as error:
        logger.warning(f'prepaid order ask lookup failed uid={uid} error={type(error).__name__}')
        _fail_open(uid, 'unavailable')
        return None
    if found.outcome != 'unused':
        CHECKS.labels(outcome=found.outcome).inc()
        return None
    try:
        first = asked_db.mark_asked(uid, ask_config.ASKED_TTL_SECONDS)
    except Exception:
        # Without the marker the next tap would be refused again: never refuse what cannot be let through.
        _fail_open(uid, 'marker_failed')
        return None
    if not first:
        CHECKS.labels(outcome='asked_before').inc()
        return None
    CHECKS.labels(outcome='asked').inc()
    logger.info(f'prepaid order ask refused first checkout uid={uid} verified={found.email_verified}')
    return {'detail': ask_config.ask_detail(found.order_name, found.email_verified), 'code': ask_config.CODE}
