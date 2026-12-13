"""Ask once before a new Stripe Checkout when the account already paid on Shopify for Omi Pro it has not used.

The rule and the switch live in ``config/prepaid_order_ask.py``. This module does the reads: the account's email
and whether it is verified (Firebase), the email's Shopify orders (Admin API, read-only), its Stripe subscriptions
(search by uid), and a 24 h Redis marker; for an order that would ask, also the account checks of Support's job
(Firebase accounts with the email, the app profile, a deletion record, Stripe customers with the email). A wrong match
costs one extra tap, never a sale: a lookup that fails or takes longer than ``LOOKUP_TIMEOUT_SECONDS`` lets the
purchase through and is counted (metric plus ``record_fallback``).

Read-only: this never writes to Stripe or Shopify. Order numbers and emails are never logged.
"""

import logging
import os
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import replace
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Optional

import httpx
import stripe
from prometheus_client import Counter

from config import prepaid_order_ask as ask_config
from database import account_deletion_marker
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
# The fields Support's switch-on job reads (switch_on.py:18). Email and last names are protected customer data.
_ORDERS_QUERY = (
    'query($q: String!) { orders(first: 20, query: $q, sortKey: CREATED_AT, reverse: true) { nodes {'
    ' name email createdAt cancelledAt displayFinancialStatus disputes { status }'
    ' customer { email lastName } billingAddress { lastName } shippingAddress { lastName }'
    ' totalRefundedSet { shopMoney { amount } }'
    ' fulfillments { displayStatus deliveredAt createdAt'
    ' fulfillmentLineItems(first: 10) { nodes { lineItem { requiresShipping } } } }'
    ' lineItems(first: 20) { nodes { title requiresShipping currentQuantity'
    ' discountedTotalSet { shopMoney { amount } } } } } } }'
)


class LookupFailed(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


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


def _stripe() -> stripe.StripeClient:
    api_key = stripe.api_key or os.getenv('STRIPE_API_KEY')
    if not api_key:
        raise LookupFailed('unconfigured')
    return _stripe_client(api_key)


def _stripe_subscriptions(uid: str) -> list[dict]:
    """Every subscription of this account, any status and any Stripe customer (Support grants may sit on another)."""
    escaped = uid.replace('\\', '\\\\').replace("'", "\\'")
    try:
        page = _stripe().subscriptions.search(
            params={'query': f"metadata['uid']:'{escaped}'", 'limit': 100, 'expand': ['data.discounts']}
        )
    except stripe.StripeError as error:
        raise LookupFailed('unavailable') from error
    return [subscription.to_dict() for subscription in page.data]


def _discounted_since(subscriptions: list[dict], since: datetime) -> bool:
    """daily.py:67: a discounted invoice after the order shows a code was used. A ``once`` coupon (the first-month
    code) leaves the subscription after its first invoice, so only the invoice still shows it."""
    customers = sorted({str(sub['customer']) for sub in subscriptions if isinstance(sub.get('customer'), str)})
    for customer in customers:
        try:
            invoices = _stripe().invoices.list(
                params={'customer': customer, 'created': {'gt': int(since.timestamp())}, 'limit': 100}
            )
        except stripe.StripeError as error:
            raise LookupFailed('unavailable') from error
        for invoice in invoices.data:
            if any((amount or {}).get('amount') for amount in invoice.to_dict().get('total_discount_amounts') or []):
                return True
    return False


def _live_plan_on_email(email: str) -> bool:
    """switch_on.py:71: a live subscription on any Stripe customer with this email (customers carry the email as
    the job queries it, lowercased; their expanded subscriptions are the ones not canceled)."""
    try:
        customers = _stripe().customers.list(
            params={'email': email.strip().lower(), 'limit': 20, 'expand': ['data.subscriptions']}
        )
    except stripe.StripeError as error:
        raise LookupFailed('unavailable') from error
    for customer in customers.data:
        subscriptions = (customer.to_dict().get('subscriptions') or {}).get('data') or []
        if any(subscription.get('status') in ask_config.LIVE_STATUSES for subscription in subscriptions):
            return True
    return False


def _account_skip(uid: str, email: str) -> Optional[str]:
    """The job's account checks, read only for an order that would ask: exactly one Firebase account with the email
    and it is this enabled one (switch_on.py:55), an app profile (:66-67), no deletion record (:68), and no app plan
    in Firestore or Stripe (:69-72)."""
    if auth_db.accounts_with_email(email) != [(uid, False)]:
        return 'account_not_usable'
    profile, plan = asked_db.app_profile_plan(uid)
    if not profile:
        return 'no_app_profile'
    if account_deletion_marker.get_user_deletion_wipe_status(uid) is not None:
        return 'account_deleting'
    if plan not in (None, 'basic') or _live_plan_on_email(email):
        return 'has_plan'
    return None


def _lookup(uid: str) -> ask_config.Verdict:
    if asked_db.asked(uid):
        return ask_config.Verdict('asked_before')
    email, email_verified = auth_db.get_email_and_verified(uid)
    if not email:
        return ask_config.Verdict('no_email')
    if not email_verified:
        # Support switches on only for a verified email (switch_on.py:57); an unverified one may not be the buyer's.
        return ask_config.Verdict('unverified')
    orders = _shopify_orders(email)
    if not ask_config.plan_orders(orders, email):
        return ask_config.Verdict('no_paid_plan')
    subscriptions = _stripe_subscriptions(uid)
    verdict = ask_config.judge(orders, subscriptions, email, datetime.now(timezone.utc))
    if verdict.outcome != 'unused':
        return verdict
    if verdict.created is not None and _discounted_since(subscriptions, verdict.created):
        return replace(verdict, outcome='code_used')
    skip = _account_skip(uid, email)
    return replace(verdict, outcome=skip) if skip else verdict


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
    raises. Off (the default) does no lookup at all. ``promotion`` is the code typed for this Checkout, resolved."""
    if not ask_config.owner_admitted(uid):
        return None
    if promotion is not None and ask_config.is_shopify_plan_coupon(stripe_utils.promotion_code_coupon_id(promotion)):
        CHECKS.labels(outcome='using_code').inc()
        return None
    try:
        future = prepaid_order_ask_executor.submit(_lookup, uid)
    except ExecutorSaturatedError:
        _fail_open(uid, 'capacity_full')
        return None
    except Exception:
        # A pool that cannot take work (shut down) must not turn into a 500 at Checkout.
        _fail_open(uid, 'enqueue_failed')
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
    CHECKS.labels(outcome='asked' if found.delivered else 'asked_undelivered').inc()
    logger.info(f'prepaid order ask refused first checkout uid={uid} term={found.term} delivered={found.delivered}')
    return {'detail': ask_config.ask_detail(found.order_name, found.term, found.delivered), 'code': ask_config.CODE}
