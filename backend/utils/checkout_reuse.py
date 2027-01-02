"""Reopen only a directly verified receipt or the in-flight attempt that produced it."""

import hashlib
import json
import time
from typing import Any
from urllib.parse import urlsplit

import stripe

from database import checkout_intents
from utils.checkout_verification import AlreadySubscribed, uncertain, valid_id, verified_plan
from utils.observability import checkout as metrics


def offer(params: dict[str, Any]) -> str:
    # Include platform, attribution, trial, redirects and future builder options by default.
    # The intent binds the (possibly provisional) customer separately.
    terms = {k: v for k, v in params.items() if k not in ('customer', 'customer_update')}
    return hashlib.sha256(json.dumps(terms, sort_keys=True).encode()).hexdigest()


def _owned(session: Any, uid: str, customer: str) -> bool:
    if not isinstance(session, dict) or not isinstance(session.get('metadata'), dict):
        uncertain('checkout_session')
        return False
    meta = session['metadata']
    return (
        session.get('customer') == customer
        and session.get('mode') == 'subscription'
        and session.get('client_reference_id') == uid
        and meta.get('uid') == uid
        and not meta.get('app_id')
    )


def _check_completion(session: Any, uid: str, customer: str) -> None:
    subscription = session.get('subscription')
    if subscription and verified_plan(uid, subscription, customer) is not None:
        raise AlreadySubscribed
    if not subscription:
        uncertain('checkout_completion')


def _read(sid: str, uid: str, customer: str) -> Any:
    try:
        session = stripe.checkout.Session.retrieve(sid, expand=['line_items', 'total_details.breakdown'])
        if session.get('id') != sid or not _owned(session, uid, customer):
            uncertain('checkout_session')
            return None
        if (
            session.get('status') == 'complete'
            or session.get('payment_status') == 'paid'
            or session.get('subscription')
        ):
            _check_completion(session, uid, customer)
        return session
    except AlreadySubscribed:
        raise
    except Exception:
        uncertain('checkout_session', 'unavailable')
        return None


def _open(session: Any) -> bool:
    return (
        session.get('status') == 'open'
        and session.get('payment_status') in ('unpaid', 'no_payment_required')
        and not session.get('subscription')
        and type(session.get('expires_at')) is int
        and session['expires_at'] > time.time()
    )


def _discounts(session: Any) -> list[dict[str, str]]:
    # A buyer can enter a code on the hosted page after the server stamped the original offer.
    result = []
    for row in session['total_details']['breakdown']['discounts']:
        discount = row['discount']
        if discount.get('promotion_code'):
            result.append({'promotion_code': discount['promotion_code']})
        else:
            result.append({'coupon': discount['coupon']['id']})
    return result


def _matches(session: Any, params: dict[str, Any], digest: str) -> bool:
    try:
        meta = session['metadata']
        if meta.get('omi_offer') != digest:
            if not meta.get('omi_offer'):
                uncertain('checkout_terms')
            return False
        context = {k: v for k, v in meta.items() if k not in ('omi_offer', 'omi_attempt', 'omi_guard_lane')}
        lines = session['line_items']
        url = urlsplit(session['url'])
        matches = (
            meta.get('omi_guard_lane') == 'verified'
            and context == params['metadata']
            and url.scheme == 'https'
            and url.netloc == 'checkout.stripe.com'
            and url.path.rstrip('/').split('/')[-1] == session['id']
            and session['currency'] == params['currency']
            and lines['has_more'] is False
            and [{'price': row['price']['id'], 'quantity': row['quantity']} for row in lines['data']]
            == params['line_items']
            and (session.get('allow_promotion_codes') or False) is params.get('allow_promotion_codes', False)
            and _discounts(session) == params.get('discounts', [])
        )
        if not matches:
            uncertain('checkout_terms')
        return matches
    except Exception:
        uncertain('checkout_terms')
        return False


def _expire(sid: str, uid: str, customer: str) -> None:
    try:
        result = stripe.checkout.Session.expire(sid)
        if result.get('id') == sid and result.get('status') == 'expired':
            return
    except Exception:
        pass
    # A successful payment may have won the race. Never infer a subscription from the error.
    current = _read(sid, uid, customer)
    if current is None or current.get('status') != 'expired':
        metrics.UNCERTAIN.labels('verified').inc()
        uncertain('checkout_expiry', 'unavailable')


def replace(
    uid: str,
    pending: dict[str, Any],
    attempt: str | None,
    digest: str,
    params: dict[str, Any],
) -> tuple[stripe.checkout.Session | None, str | None]:
    """Check *all* completions before choosing a link. A list result alone never authorizes a return or expiry."""
    customer = pending.get('customer')
    prior = pending.get('session')
    if not valid_id(customer, 'cus_'):
        if prior:
            uncertain('checkout_customer')
        return None, None
    ids: set[str] = set()
    in_flight = None
    if valid_id(prior, 'cs_'):
        ids.add(prior)
        if attempt and attempt == pending.get('attempt'):
            in_flight = prior
    try:
        page = stripe.checkout.Session.list(customer=customer, created={'gte': int(time.time()) - 86400}, limit=100)
        for item in page.data:
            if not _owned(item, uid, customer) or not valid_id(item.get('id'), 'cs_'):
                continue
            if item.get('status') == 'complete' or item.get('payment_status') == 'paid':
                _check_completion(item, uid, customer)
            if attempt and item['metadata'].get('omi_attempt') == attempt:
                in_flight = item['id']
            if item.get('status') == 'open' or item['id'] == in_flight:
                ids.add(item['id'])
        if getattr(page, 'has_more', False):
            uncertain('checkout_history')
    except AlreadySubscribed:
        raise
    except Exception:
        uncertain('checkout_history', 'unavailable')

    opened: list[str] = []
    candidate = None
    # Never replay the cached create response of an observed but now unverifiable attempt.
    retired = in_flight
    for sid in sorted(ids):
        session = _read(sid, uid, customer)
        if session is None:
            continue
        key = session['metadata'].get('omi_attempt')
        current = attempt and key == attempt
        if not _open(session):
            if current:
                retired = sid
            if session.get('status') not in ('expired', 'complete'):
                uncertain('checkout_session')
            continue
        # An account can have other subscription products. Do not close those forms.
        if session['metadata'].get('sub_type') != params['metadata'].get('sub_type'):
            uncertain('checkout_session')
            continue
        if current or (attempt and sid == prior and key and key == pending.get('attempt')):
            if _matches(session, params, digest):
                if candidate is None or current:
                    candidate = sid, key
            elif current and sid != prior and session['metadata'].get('omi_offer') not in (None, '', digest):
                # A concurrent request won this key with other terms. Never destroy its checkout.
                raise checkout_intents.AccountChanged
            elif current:
                retired = sid
        opened.append(sid)

    for sid in opened:
        if not candidate or sid != candidate[0]:
            checkout_intents.intent(uid, params.get('customer'), previous=pending, validate_only=True)
            _expire(sid, uid, customer)
    if candidate:
        # Don't return a link that closed while another session was being checked or expired.
        sid, key = candidate
        latest = _read(sid, uid, customer)
        if (
            latest is not None
            and _open(latest)
            and latest['metadata'].get('omi_attempt') == key
            and _matches(latest, params, digest)
        ):
            return latest, None
        uncertain('checkout_reuse')
        if key == attempt:
            retired = sid
    return None, retired
