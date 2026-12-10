"""Customer-level exclusion shared by the live stay offer and the cancel-flow experiment."""

import uuid
from typing import Optional

import stripe

from database import redis_db

STAY_CLAIM = 'omi_retention_offer_subscription'
STAY_RESUME = 'omi_retention_scheduled_resume'
STAY_APPLIED = 'omi_retention_offer_applied'
CANCEL_CLAIM = 'omi_cancel_offer_subscription'
CANCEL_APPLIED = 'omi_cancel_offer_applied'
CANCEL_QUOTE = 'omi_cancel_offer_quote'
LOCK_TTL_SECONDS = 120

_RELEASE_IF_OWNER = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"
_RENEW_IF_OWNER = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('expire', KEYS[1], ARGV[2]) else return 0 end"
)


def _retrieve_customer(customer_id: str):
    """Both offers need the live customer's claim metadata, including during reconciliation."""
    if not isinstance(customer_id, str) or not customer_id or customer_id.strip() != customer_id:
        raise ValueError('no_customer')
    customer = stripe.Customer.retrieve(customer_id)
    if (
        not isinstance(customer, dict)
        or customer.get('object') != 'customer'
        or customer.get('id') != customer_id
        or customer.get('deleted', False) is not False
        or not isinstance(customer.get('metadata'), dict)
    ):
        raise ValueError('no_customer')
    return customer


def retrieve_subscription(subscription_id: str, *, expected_customer: Optional[str] = None):
    sub = stripe.Subscription.retrieve(subscription_id, expand=['items.data.price', 'discounts'])
    if sub.get('id') != subscription_id:
        raise ValueError('no_subscription')
    customer_id = sub.get('customer')
    if expected_customer is not None and customer_id != expected_customer:
        raise ValueError('no_customer')
    return sub, _retrieve_customer(customer_id)


def hold_lock(customer_id: str, token: str) -> None:
    """Renews the lease right before a Stripe write; a worker that lost it stops without writing."""
    if not redis_db.r.eval(_RENEW_IF_OWNER, 1, f'retention_offer:{customer_id}', token, LOCK_TTL_SECONDS):
        raise ValueError('lease_lost')


def acquire_lock(customer_id: str) -> Optional[str]:
    """Per-customer lease; returns the owner token, or None when another worker holds it."""
    token = uuid.uuid4().hex
    return token if redis_db.r.set(f'retention_offer:{customer_id}', token, ex=LOCK_TTL_SECONDS, nx=True) else None


def release_lock(customer_id: str, token: str) -> None:
    """Deletes the lease only if this worker still owns it."""
    redis_db.r.eval(_RELEASE_IF_OWNER, 1, f'retention_offer:{customer_id}', token)


def claim(customer_id: str, subscription_id: str, metadata_key: str, *, scheduled_resume: bool = False) -> None:
    """Record this subscription as the customer's one redemption.

    Both offers use the live stay-offer key. Different metadata keys or subscription IDs
    conflict at Stripe even if a worker stalls inside the claim and loses its lease.
    Stripe caches failures for 24h, so re-read the customer to resolve an uncertain write.
    """
    metadata = {metadata_key: subscription_id}
    if scheduled_resume:
        metadata[STAY_RESUME] = '1'
    try:
        stripe.Customer.modify(
            customer_id,
            metadata=metadata,
            idempotency_key=f'retention-claim-{customer_id}',
        )
        return
    except stripe.IdempotencyError:
        raise ValueError('already_used')
    except stripe.StripeError:
        current = _retrieve_customer(customer_id)['metadata']
        claimed_by = current.get(metadata_key)
    if claimed_by == subscription_id and (
        metadata_key != STAY_CLAIM or current.get(STAY_RESUME) == metadata.get(STAY_RESUME)
    ):
        return  # the write landed even though the response failed
    if claimed_by:
        raise ValueError('already_used')
    # Nothing claimed and the key holds a cached failure: no claim, no discount; retry after it expires.
    raise ValueError('unavailable')
