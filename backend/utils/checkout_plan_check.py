"""Finish a checkout's search for an existing plan when Stripe could not answer it at purchase time.

An outage must not stop a buyer, so the checkout goes through and its subscription carries ``MARK: pending``.
Every later event of that subscription while it is live searches again until Stripe answers, then stores
``clear`` or ``duplicate`` on it. This only records: a second plan is never canceled or refunded here.

Open cases: Stripe subscription search ``metadata['omi_plan_check']:'duplicate'`` (or ``'pending'``).
"""

import logging
from typing import Any, Mapping

import stripe

from utils import subscription as subscription_utils
from utils.executors import run_blocking, stripe_executor
from utils.observability import checkout as checkout_metrics

logger = logging.getLogger(__name__)

MARK = 'omi_plan_check'
EVENTS = ('customer.subscription.created', 'customer.subscription.updated')


def wants(event: Mapping[str, Any]) -> bool:
    if event.get('type') not in EVENTS:
        return False
    subscription = event['data']['object']
    metadata = subscription.get('metadata') or {}
    return (
        metadata.get(MARK) == 'pending'
        and bool(metadata.get('uid'))
        and not metadata.get('app_id')
        and subscription.get('status') in ('active', 'trialing')
    )


def _check(uid: str, subscription_id: str) -> str:
    try:
        found = subscription_utils.has_renewing_plan(uid, except_id=subscription_id)
        result = 'duplicate' if found else 'clear'
        stripe.Subscription.modify(subscription_id, metadata={MARK: result})
        return result
    except stripe.StripeError as error:
        # The mark stays pending, so the subscription's next event searches again.
        logger.warning('Checkout plan check unavailable: %s', type(error).__name__)
        return 'unavailable'


async def run(event: Mapping[str, Any]) -> None:
    """Background task after the webhook response; it cannot fail the webhook."""
    subscription = event['data']['object']
    result = await run_blocking(stripe_executor, _check, subscription['metadata']['uid'], subscription['id'])
    checkout_metrics.PLAN_CHECKS.labels(result).inc()
    if result == 'duplicate':
        logger.warning('Checkout plan check found a second renewing plan')
