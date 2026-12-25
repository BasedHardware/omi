"""Resolve a repeated Omi subscription purchase before webhook delivery."""

import hashlib
import json
import logging
import time
from typing import Any, Callable, Iterable, Mapping, TypeVar
from uuid import uuid4

import stripe

from database import checkout_intents
from utils import stripe_uid_heal
from utils.observability.fallback import record_fallback
from utils.observability import checkout as metrics
from utils import subscription_mutation
from utils.billing_reads import stripe_read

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
        except stripe.IdempotencyError as exc:
            # Concurrent requests with different terms share an attempt. Stripe
            # refuses the losing parameters instead of creating two sessions.
            raise checkout_intents.AccountChanged from exc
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
    for sub in recent.data:
        if _live(sub, uid) and sub.get('created', 0) >= time.time() - 86400:
            # Search can also lag a cancellation. Confirm the current state.
            if not sub.get('id') or _live(stripe.Subscription.retrieve(sub['id']), uid):
                raise AlreadySubscribed


def _check_completed(session: Any) -> None:
    if session.get('status') != 'complete' and session.get('payment_status') != 'paid':
        return
    subscription = session.get('subscription')
    if (
        subscription
        and not isinstance(subscription, str)
        and subscription.get('status') in ('canceled', 'incomplete_expired')
    ):
        return
    raise AlreadySubscribed


def _expire(session_id: str, uid: str, customer: str | None, lane: str) -> bool:
    """True once the unpaid session is closed. Raises AlreadySubscribed when payment came first."""
    try:
        expired = stripe.checkout.Session.expire(session_id)
        _check_completed(expired)
        if expired.get('status') == 'expired':
            return True
    except stripe.StripeError as error:
        logger.warning('Checkout expiry requires verification: %s', type(error).__name__)
    # Payment may have won the race, or Stripe may have applied the expiry and lost its response.
    try:
        current = stripe.checkout.Session.retrieve(session_id, expand=['subscription'])
        if not stripe_uid_heal.owned(current, uid, customer):
            raise checkout_intents.AccountChanged
        _check_completed(current)
        if current.get('status') == 'expired':
            return True
    except stripe.StripeError as error:
        _degraded(error)
    metrics.UNCERTAIN.labels(lane).inc()
    return False


def _sessions(
    started: str | None, customers: Iterable[str], failed: Callable[[stripe.StripeError], None]
) -> dict[str, stripe.checkout.Session]:
    """The checkout this account started last, and each one of the last day on these customers."""
    sessions: dict[str, stripe.checkout.Session] = {}
    if started:
        try:
            prior = stripe_read(
                stripe.checkout.Session.retrieve, 'checkout.sessions', 'retrieve', started, expand=['subscription']
            )
            sessions[prior.id] = prior
        except stripe.StripeError as error:
            failed(error)
    for customer in customers:
        try:
            recent = stripe_read(
                stripe.checkout.Session.list,
                'checkout.sessions',
                'list',
                customer=customer,
                created={'gte': int(time.time()) - 86400},
                limit=100,
                expand=['data.subscription'],
            )
            for item in recent.data:
                if item.id not in sessions or item.get('status') != 'open':
                    sessions[item.id] = item
        except stripe.StripeError as error:
            failed(error)
    return sessions


def _required(error: stripe.StripeError) -> None:
    if error.code != 'resource_missing':
        raise error


def already_bought(uid: str, user: Mapping[str, Any], counts: Callable[[Any], bool], *, close: bool) -> bool:
    """Has this person paid by card for a plan the account may not show yet? Asked before a prepaid code or month.

    ``user`` holds the account's checkout reference and Stripe customer. ``counts`` says which subscription stands
    in the way. The checkout itself answers first: search can miss a payment made seconds ago. An unpaid checkout is
    closed, so it cannot be paid next to the prepaid plan; with ``close`` off it is left alone and asks for a retry.
    Raises a StripeError or Unavailable when the answer is not certain.
    """
    pending = user.get(checkout_intents.CHECKOUT_INTENT_FIELD) or {}
    customers = {c for c in (pending.get('customer'), user.get('stripe_customer_id')) if c}
    unpaid = []
    for session in _sessions(pending.get('session'), sorted(customers), _required).values():
        if not stripe_uid_heal.owned(session, uid, None):
            continue
        if session.get('status') == 'complete' or session.get('payment_status') == 'paid':
            bought = session.get('subscription')
            if not isinstance(bought, Mapping) or counts(bought):
                return True
        elif session.get('status') == 'open':
            unpaid.append(session.id)
    if any(counts(found) for found in stripe_uid_heal.verified_candidates(uid)):
        return True
    if unpaid and not close:
        raise subscription_mutation.Unavailable('An open checkout can still be paid')
    for session_id in unpaid:
        try:
            closed = _expire(session_id, uid, None, 'prepaid')
        except AlreadySubscribed:
            return True
        except checkout_intents.AccountChanged:
            closed = False
        if not closed:
            raise subscription_mutation.Unavailable('An open checkout could not be closed')
    return False


def _replace(
    uid: str, pending: dict[str, Any], lane: str, attempt: str | None, offer: str, billing_customer: str | None
) -> stripe.checkout.Session | None:
    customer = pending.get('customer')
    sessions = _sessions(pending.get('session'), [customer] if customer else [], _degraded)

    opened = []
    current = None
    for session in sessions.values():
        if not stripe_uid_heal.owned(session, uid, customer):
            continue
        _check_completed(session)
        meta = session.get('metadata') or {}
        if session.get('status') != 'open' or session.get('expires_at', 0) <= time.time():
            if attempt and meta.get('omi_attempt') == attempt:
                current = session
            continue
        # A sibling request (or lost response) may have just created this very
        # attempt. It has not yet been published, so it isn't a previous showing.
        if attempt and meta.get('omi_attempt') == attempt:
            if meta.get('omi_offer') != offer or not session.get('url'):
                raise checkout_intents.AccountChanged
            current = session
        else:
            opened.append(session.id)
    if pending.get('session') and pending['session'] not in sessions and (pending.get('expires_at') or 0) > time.time():
        # Nothing confirms ownership at Stripe during this outage. Do not expire
        # an unverified session. Count the same residual risk as a failed expiry.
        metrics.UNCERTAIN.labels(lane).inc()
    if opened:
        # A slow request must not close a newer showing it discovered in a
        # stale list after another request already published its successor.
        checkout_intents.intent(uid, billing_customer, previous=pending, validate_only=True)
    for session_id in opened:
        _expire(session_id, uid, customer, lane)
    return current


def _guarded(uid: str, params: dict[str, Any], lane: str) -> tuple[stripe.checkout.Session, str]:
    started = metrics.request_start()
    billing_customer = params.get('customer')
    pending = checkout_intents.intent(uid, billing_customer)
    # Check across billing identities before expiring or replacing any link.
    try:
        _check_legacy(uid)
    except stripe.StripeError as error:
        _degraded(error)
    terms = {k: params.get(k) for k in ('line_items', 'currency', 'discounts', 'allow_promotion_codes')}
    terms['subscription_data'] = {k: v for k, v in params['subscription_data'].items() if k != 'metadata'}
    offer = hashlib.sha256(json.dumps(terms, sort_keys=True).encode()).hexdigest()
    if pending.get('billing_customer') != billing_customer:
        if pending.get('customer') != billing_customer:
            _replace(uid, pending, lane, None, offer, billing_customer)
        pending = checkout_intents.intent(uid, billing_customer, previous=pending)
    # Every completed POST advances the receipt. Concurrent requests reading
    # its predecessor share a key regardless of attribution or customer timeout.
    predecessor = pending.get('session') or ''
    attempt = hashlib.sha256(f"{pending['seed']}:{predecessor}".encode()).hexdigest()
    # A sibling can finish while this handler is still doing admission checks
    # or waiting on its first Firestore transaction. Keep the winner's key.
    published = pending.get('published_at')
    if pending.get('attempt') and published and published.timestamp() >= started:
        attempt = pending['attempt']
    customer = pending.get('customer')
    if not customer and not pending.get('session') and not pending.get('customer_reserved'):
        try:
            customer = _create_once(
                stripe.Customer.create, metadata={'uid': uid}, idempotency_key='omi-customer-' + pending['seed']
            ).id
        except stripe.StripeError as error:
            _degraded(error)
        pending = checkout_intents.intent(uid, billing_customer, previous=pending, customer=customer)
        customer = pending.get('customer')

    session = _replace(uid, pending, lane, attempt, offer, billing_customer)
    if session is not None and (session.get('status') != 'open' or session.get('expires_at', 0) <= time.time()):
        # A lost create response can outlive its session. Do not replay
        # Stripe's cached original open response after expiry or cancellation.
        attempt = hashlib.sha256(f"{pending['seed']}:{session.id}".encode()).hexdigest()
        session = None
    outcome = 'recovered'
    if session is None:
        if customer:
            params.update(customer=customer, customer_update={'name': 'auto', 'address': 'auto'})
        params['metadata'].update(omi_offer=offer, omi_attempt=attempt, omi_guard_lane=lane)
        session = _create_once(stripe.checkout.Session.create, idempotency_key=f'omi-checkout-{attempt}', **params)
        outcome = 'created'
    checkout_intents.intent(
        uid,
        billing_customer,
        previous=pending,
        customer=customer,
        session=session.id,
        attempt=attempt,
        expires_at=getattr(session, 'expires_at', None) or int(time.time()) + 86400,
    )
    return session, outcome


def create(uid: str, params: dict[str, Any]) -> stripe.checkout.Session:
    try:
        lane = checkout_intents.rollout(uid)
    except Exception as error:
        logger.warning('Checkout switch unavailable: %s', type(error).__name__)
        record_fallback(
            component='feature_flags',
            from_mode='checkout_guard',
            to_mode='legacy',
            reason='unavailable',
            outcome='degraded',
        )
        lane = 'legacy'
    metrics.mark(lane, 'error')
    if lane == 'legacy':
        session = stripe.checkout.Session.create(idempotency_key=str(uuid4()), **params)
        metrics.mark(lane, 'created')
        return session
    try:
        session, outcome = _guarded(uid, params, lane)
    except AlreadySubscribed:
        metrics.mark(lane, 'guard_400')
        raise
    except checkout_intents.AccountChanged:
        metrics.mark(lane, 'guard_409')
        raise
    metrics.mark(lane, outcome)
    return session
