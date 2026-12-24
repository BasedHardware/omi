"""Resolve a repeated Omi subscription purchase before webhook delivery."""

import hashlib
import json
import logging
import time
from typing import Any, Callable, TypeVar

import stripe

from database import checkout_intents
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
T = TypeVar('T')


class AlreadySubscribed(Exception):
    pass


def _degraded(error: stripe.StripeError) -> None:
    logger.warning('Stripe checkout preflight unavailable: %s', type(error).__name__)
    record_fallback(
        component='webhook', from_mode='checkout_guard', to_mode='checkout', reason='unavailable', outcome='degraded'
    )


def _create_once(create: Callable[..., T], **kwargs: Any) -> T:
    # Concurrent Stripe requests can return 409 while the first request owns the key.
    delays = iter((0.1, 0.3, 0.6))
    while True:
        try:
            return create(**kwargs)
        except stripe.StripeError as exc:
            if exc.code != 'idempotency_key_in_use' and exc.http_status != 409:
                raise
            delay = next(delays, None)
            if delay is None:
                raise checkout_intents.AccountChanged from exc
            time.sleep(delay)


def _live(sub: Any, uid: str) -> bool:
    metadata = sub.get('metadata') or {}
    return (
        metadata.get('uid') == uid
        and not metadata.get('app_id')
        and sub.get('status') not in ('canceled', 'incomplete_expired')
    )


def _check_legacy(uid: str) -> None:
    # Legacy Checkout let Stripe choose a customer on completion. Search is eventually
    # consistent, so new attempts always use the direct session/customer probes below.
    value = uid.replace('\\', '\\\\').replace("'", "\\'")
    recent = stripe.Subscription.search(query=f"metadata['uid']:'{value}'", limit=10)
    if any(_live(sub, uid) and sub.get('created', 0) >= time.time() - 86400 for sub in recent.data):
        raise AlreadySubscribed


def _existing(uid: str, pending: dict[str, Any], offer: str) -> stripe.checkout.Session | None:
    customer = pending.get('customer')
    sessions: dict[str, stripe.checkout.Session] = {}
    if pending.get('session'):
        try:
            prior = stripe.checkout.Session.retrieve(pending['session'], expand=['subscription'])
            sessions[prior.id] = prior
        except stripe.StripeError as error:
            _degraded(error)
    if customer:
        try:
            # A different offer may have completed while this tab was open.
            recent = stripe.checkout.Session.list(
                customer=customer, created={'gte': int(time.time()) - 86400}, limit=100, expand=['data.subscription']
            )
            sessions.update((item.id, item) for item in recent.data)
        except stripe.StripeError as error:
            _degraded(error)

    reusable = None
    for session in sessions.values():
        meta = session.get('metadata') or {}
        if (
            session.get('mode') != 'subscription'
            or session.get('client_reference_id') != uid
            or meta.get('uid') != uid
            or meta.get('app_id')
            or (customer and session.get('customer') != customer)
        ):
            continue
        if session.get('status') == 'complete':
            sub = session.get('subscription')
            # Both lookup requests expand subscription. Never treat an unexpanded
            # successful completion as evidence that the subscription was canceled.
            if (isinstance(sub, str) or not sub) and session.get('payment_status') in ('paid', 'no_payment_required'):
                raise AlreadySubscribed
            if sub and not isinstance(sub, str) and _live(sub, uid):
                raise AlreadySubscribed
        if (
            session.get('status') == 'open'
            and session.get('expires_at', 0) > time.time()
            and session.get('url')
            and session.get('customer') == customer
            and meta.get('omi_offer') == offer
        ):
            reusable = session
    return reusable


def create(uid: str, params: dict[str, Any]) -> stripe.checkout.Session:
    billing_customer = params.get('customer')
    pending = checkout_intents.intent(uid, billing_customer)
    customer = pending.get('customer')
    offer = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
    if not customer and not pending.get('session'):
        try:
            _check_legacy(uid)
        except stripe.StripeError as error:
            _degraded(error)
        try:
            customer = _create_once(
                stripe.Customer.create, metadata={'uid': uid}, idempotency_key='omi-customer-' + pending['seed']
            ).id
            # A lost Session.create response can be resolved by listing this customer.
            pending = checkout_intents.intent(uid, billing_customer, previous=pending, customer=customer)
        except stripe.StripeError as error:
            _degraded(error)

    reusable = _existing(uid, pending, offer)
    if reusable is None:
        if customer:
            params.update(customer=customer, customer_update={'name': 'auto', 'address': 'auto'})
        params['metadata']['omi_offer'] = offer
        # A terminal checkout must rotate the key: Stripe replays the original
        # create response (including its now-stale open URL) for the same key.
        predecessor = pending.get('session', '')
        key = hashlib.sha256(f"{pending['seed']}:{customer}:{offer}:{predecessor}".encode()).hexdigest()
        reusable = _create_once(stripe.checkout.Session.create, idempotency_key='omi-checkout-' + key, **params)
    checkout_intents.intent(uid, billing_customer, previous=pending, customer=customer, session=reusable.id)
    return reusable
