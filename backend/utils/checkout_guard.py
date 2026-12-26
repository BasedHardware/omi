"""Resolve a repeated Omi subscription purchase before webhook delivery."""

import hashlib
import json
import logging
import time
from typing import Any, Callable, TypeVar
from uuid import uuid4

import stripe

from database import checkout_intents
from utils.observability.fallback import record_fallback
from utils.observability import checkout as metrics

logger = logging.getLogger(__name__)
T = TypeVar('T')


class AlreadySubscribed(Exception):
    pass


class ExistingPlan(AlreadySubscribed):
    """A plan older than a day that can charge again, which the buyer can manage."""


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


def _mark_unchecked(params: dict[str, Any], unchecked: bool) -> None:
    for metadata in (params['metadata'], params['subscription_data']['metadata']):
        metadata.pop('omi_plan_check', None)
        if unchecked:
            metadata['omi_plan_check'] = 'pending'


def _create_session(key: str, params: dict[str, Any]) -> stripe.checkout.Session:
    try:
        return _create_once(stripe.checkout.Session.create, idempotency_key=key, **params)
    except checkout_intents.AccountChanged as conflict:
        if not isinstance(conflict.__cause__, stripe.IdempotencyError):
            raise
        # Of two taps, only one may have reached the plan search. A second key would open a second payable
        # checkout, so ask for the other tap's session with its mark. Different terms are refused again.
        _mark_unchecked(params, 'omi_plan_check' not in params['metadata'])
        return _create_once(stripe.checkout.Session.create, idempotency_key=key, **params)


def _live(sub: Any, uid: str) -> bool:
    metadata = sub.get('metadata') or {}
    return (
        metadata.get('uid') == uid
        and not metadata.get('app_id')
        and sub.get('status') not in ('canceled', 'incomplete_expired')
    )


def _check_existing(uid: str) -> None:
    # Imported here: utils.subscription imports utils.stripe, which imports this module.
    from utils.subscription import is_renewing_plan

    # Legacy Checkout let Stripe choose a customer on completion. Search is eventually
    # consistent, so new attempts always use the direct session/customer probes below.
    value = uid.replace('\\', '\\\\').replace("'", "\\'")
    hits = stripe.Subscription.search(query=f"metadata['uid']:'{value}'", limit=100)
    for sub in hits.data:
        if not _live(sub, uid):
            continue
        recent = sub.get('created', 0) >= time.time() - 86400
        if not recent and not is_renewing_plan(uid, sub):
            continue
        # Search can also lag a cancellation. Confirm the current state.
        live = stripe.Subscription.retrieve(sub['id']) if sub.get('id') else sub
        if recent and _live(live, uid):
            raise AlreadySubscribed
        # An older plan can live on a Stripe customer the account does not name.
        if not recent and _live(live, uid) and is_renewing_plan(uid, live):
            raise ExistingPlan


def _owned(session: Any, uid: str, customer: str | None) -> bool:
    meta = session.get('metadata') or {}
    return (
        session.get('mode') == 'subscription'
        and session.get('client_reference_id') == uid
        and meta.get('uid') == uid
        and not meta.get('app_id')
        and (not customer or session.get('customer') == customer)
    )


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


def _expire(session_id: str, uid: str, customer: str | None, lane: str) -> None:
    try:
        expired = stripe.checkout.Session.expire(session_id)
        _check_completed(expired)
        if expired.get('status') == 'expired':
            return
    except stripe.StripeError as error:
        logger.warning('Checkout expiry requires verification: %s', type(error).__name__)
    # Payment may have won the race, or Stripe may have applied the expiry and lost its response.
    try:
        current = stripe.checkout.Session.retrieve(session_id, expand=['subscription'])
        if not _owned(current, uid, customer):
            raise checkout_intents.AccountChanged
        _check_completed(current)
        if current.get('status') == 'expired':
            return
    except stripe.StripeError as error:
        _degraded(error)
    metrics.UNCERTAIN.labels(lane).inc()


def _replace(
    uid: str, pending: dict[str, Any], lane: str, attempt: str | None, offer: str, billing_customer: str | None
) -> stripe.checkout.Session | None:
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
            recent = stripe.checkout.Session.list(
                customer=customer, created={'gte': int(time.time()) - 86400}, limit=100, expand=['data.subscription']
            )
            for item in recent.data:
                if item.id not in sessions or item.get('status') != 'open':
                    sessions[item.id] = item
        except stripe.StripeError as error:
            _degraded(error)

    opened = []
    current = None
    for session in sessions.values():
        if not _owned(session, uid, customer):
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
        _check_existing(uid)
    except stripe.StripeError as error:
        _degraded(error)
        # The purchase goes through; utils.checkout_plan_check searches again once it is live.
        _mark_unchecked(params, True)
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
        session = _create_session(f'omi-checkout-{attempt}', params)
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
    except AlreadySubscribed as refusal:
        metrics.mark(lane, 'guard_409' if isinstance(refusal, ExistingPlan) else 'guard_400')
        raise
    except checkout_intents.AccountChanged:
        metrics.mark(lane, 'guard_409')
        raise
    metrics.mark(lane, outcome)
    return session
