"""Authoritative Stripe Checkout Session confirmation for paid creator-app webhooks.

Owns live Stripe verification of creator-app `checkout.session.completed` deliveries before
entitlement persistence in `routers/payment.py`. Upholds the constraint that paid-app access
is granted only for a Checkout Session Stripe currently reports as complete, paid (or
`no_payment_required`), and bound to the same `app_id` and `client_reference_id`, while
transient Stripe read failures surface as retryable errors rather than dropping real purchases.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import stripe
from fastapi import HTTPException
from prometheus_client import Counter

logger = logging.getLogger(__name__)

VALID_PAYMENT_STATUSES = frozenset({'paid', 'no_payment_required'})
PAID_APP_CHECKOUT_REFUSED = Counter(
    'omi_billing_paid_app_checkout_refused_total',
    'Paid creator-app checkout webhook deliveries ignored after live Stripe session verification.',
    ['reason'],
)
_REFUSE_COUNTERS = {
    'missing_session_id': PAID_APP_CHECKOUT_REFUSED.labels(reason='missing_session_id'),
    'resource_missing': PAID_APP_CHECKOUT_REFUSED.labels(reason='resource_missing'),
    'id_mismatch': PAID_APP_CHECKOUT_REFUSED.labels(reason='id_mismatch'),
    'not_complete': PAID_APP_CHECKOUT_REFUSED.labels(reason='not_complete'),
    'unpaid': PAID_APP_CHECKOUT_REFUSED.labels(reason='unpaid'),
    'app_mismatch': PAID_APP_CHECKOUT_REFUSED.labels(reason='app_mismatch'),
    'client_mismatch': PAID_APP_CHECKOUT_REFUSED.labels(reason='client_mismatch'),
}


class PaidAppCheckoutUnavailable(Exception):
    """Transient Stripe read error while confirming a paid-app checkout session."""


def _safe_id(value: object) -> str:
    return ''.join(ch for ch in str(value) if ch >= ' ' and ch not in ('\x7f', '\x85', '\u2028', '\u2029'))[:128]


def _refuse(reason: str, session_id: object) -> None:
    _REFUSE_COUNTERS[reason].inc()
    logger.warning(
        'Ignoring paid-app checkout session %s: verification refused (%s)',
        _safe_id(session_id),
        reason,
    )
    return None


def verify_paid_app_checkout_session(session: Mapping[str, Any]) -> dict[str, Any] | None:
    """Confirm a paid-app Checkout Session with Stripe before granting entitlement (Stripe IO).

    Returns the authoritative Stripe Checkout Session dict when Stripe reports the session
    complete, paid (or ``no_payment_required`` for a 100% discount/trial), and matching the
    delivered ``app_id`` and ``client_reference_id``. Returns ``None`` on a definitive
    refusal (``resource_missing`` 404, incomplete/unpaid session, or mismatched binding).
    Raises ``PaidAppCheckoutUnavailable`` on transient Stripe or transport failures so the
    webhook returns 503 and Stripe retries without dropping a real purchase.
    """
    session_id = session.get('id')
    if not isinstance(session_id, str) or not session_id.strip():
        return _refuse('missing_session_id', session_id)

    try:
        raw: Any = stripe.checkout.Session.retrieve(session_id)
    except stripe.InvalidRequestError as e:
        if getattr(e, 'code', None) == 'resource_missing' and getattr(e, 'http_status', None) == 404:
            return _refuse('resource_missing', session_id)
        logger.warning(
            'Paid-app checkout verification unavailable for %s: %s',
            _safe_id(session_id),
            type(e).__name__,
        )
        raise PaidAppCheckoutUnavailable(type(e).__name__) from None
    except Exception as e:
        logger.warning(
            'Paid-app checkout verification unavailable for %s: %s',
            _safe_id(session_id),
            type(e).__name__,
        )
        raise PaidAppCheckoutUnavailable(type(e).__name__) from None

    live_obj: Any = raw.to_dict() if hasattr(raw, 'to_dict') else raw
    if not isinstance(live_obj, Mapping):
        logger.warning('Paid-app checkout verification returned non-mapping for %s', _safe_id(session_id))
        raise PaidAppCheckoutUnavailable('malformed_response')

    if live_obj.get('id') != session_id:
        return _refuse('id_mismatch', session_id)

    if live_obj.get('status') != 'complete':
        return _refuse('not_complete', session_id)

    if live_obj.get('payment_status') not in VALID_PAYMENT_STATUSES:
        return _refuse('unpaid', session_id)

    expected_app_id = (session.get('metadata') or {}).get('app_id')
    live_app_id = (live_obj.get('metadata') or {}).get('app_id')
    if not isinstance(expected_app_id, str) or not expected_app_id or live_app_id != expected_app_id:
        return _refuse('app_mismatch', session_id)

    expected_client_ref = session.get('client_reference_id')
    live_client_ref = live_obj.get('client_reference_id')
    if (
        not isinstance(expected_client_ref, str)
        or not expected_client_ref.startswith('uid_')
        or len(expected_client_ref) <= 4
        or live_client_ref != expected_client_ref
    ):
        return _refuse('client_mismatch', session_id)

    return dict(live_obj)


async def process_paid_app_checkout(
    session: Mapping[str, Any],
    *,
    run_blocking: Any,
    stripe_executor: Any,
    db_executor: Any,
    deletion_blocks: Any,
    record_subscription_id: Any,
    modify_subscription: Any,
    set_customer_id: Any,
    grant_paid_app: Any,
) -> str | None:
    """Verify and apply a creator-app ``checkout.session.completed`` webhook payload.

    Returns an early response message string when the delivery is ignored or blocked by an
    active account deletion; returns ``None`` after granting the paid-app entitlement so the
    caller completes with its standard success response.
    """
    logger.info('Payment completed for session: %s', _safe_id(session.get('id')))
    session_metadata = session.get('metadata') or {}
    app_id = session_metadata['app_id']
    uid = session.get('client_reference_id')
    if not isinstance(uid, str) or len(uid) < 4:
        raise HTTPException(status_code=400, detail='Invalid client')
    uid = uid[4:]

    try:
        verified_session = await run_blocking(stripe_executor, verify_paid_app_checkout_session, session)
    except PaidAppCheckoutUnavailable as error:
        raise HTTPException(503, 'App checkout session verification unavailable') from error
    if verified_session is None:
        return 'Checkout session ignored.'

    subscription_id = verified_session.get('subscription')
    if await deletion_blocks(uid, subscription_id):
        return 'Account deletion is in progress.'

    current_period_end = None
    if subscription_id:
        try:
            await run_blocking(db_executor, record_subscription_id, uid, app_id, subscription_id)
        except Exception as error:
            # Acknowledge only when a later cancel can find this purchase without Stripe Search.
            logger.warning('App subscription checkout receipt failed: %s', type(error).__name__)
            raise HTTPException(503, 'App subscription receipt unavailable') from error
        try:
            subscription = await run_blocking(
                stripe_executor,
                modify_subscription,
                subscription_id,
                metadata={'uid': uid, 'app_id': app_id},
            )
        except Exception:  # modify_subscription logs; keep granting the app as before
            subscription = None
        current_period_end = subscription.get('current_period_end') if subscription else None
        # Store the customer ID for app subscription so that it is easy to cancel the subscription
        customer_id = verified_session.get('customer')
        if customer_id:
            await run_blocking(db_executor, set_customer_id, app_id, uid, customer_id)
    await run_blocking(db_executor, grant_paid_app, app_id, uid, current_period_end)
    return None
