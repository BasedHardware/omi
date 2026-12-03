"""Backfill one bounded page of legacy Stripe owner bindings without inferring email proof."""

import argparse
import os

import stripe
from google.cloud.firestore_v1 import FieldFilter

from config.plan_catalog import PAID_PLAN_IDS
from database import billing_recovery_owners as owners
from database._client import get_data_plane_firestore_client


def backfill_page(keys: owners.RecoveryKeys, limit: int, *, apply: bool) -> bool:
    client = get_data_plane_firestore_client()
    progress = client.collection(owners.CHECKOUT_COLLECTION).document(keys.digest('backfill', 'stripe-owners'))
    cursor = (progress.get().to_dict() or {}).get('after_uid')
    users = client.collection('users')
    query = (
        users.where(filter=FieldFilter('subscription.plan', 'in', sorted(PAID_PLAN_IDS)))
        .select(['subscription.provider', 'subscription.stripe_subscription_id'])
        .order_by('__name__')
        .limit(limit)
    )
    if cursor:
        query = query.start_after({'__name__': users.document(cursor)})
    page = list(query.stream())
    for account in page:
        subscription = (account.to_dict() or {}).get('subscription') or {}
        subscription_id = subscription.get('stripe_subscription_id')
        if subscription.get('provider') == 'play' or not (subscription_id or '').startswith('sub_'):
            continue
        try:
            live = stripe.Subscription.retrieve(subscription_id)
        except stripe.InvalidRequestError as error:
            if error.code == 'resource_missing':
                continue
            # Stripe exception strings can include the account reference.
            raise RuntimeError('Stripe could not verify an owner; cursor retained') from None
        except stripe.StripeError:
            raise RuntimeError('Stripe is unavailable; cursor retained') from None
        metadata = live.get('metadata') or {}
        if metadata.get('uid') != account.id or metadata.get('app_id'):
            continue
        if apply:
            try:
                owners.record_stripe_owner(keys, subscription_id, account.id)
            except owners.RecoveryRefused:
                continue
    if apply and page:
        progress.set({'after_uid': page[-1].id})
    return len(page) == limit


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, default=50)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.limit <= 100:
        parser.error('--limit must be between 1 and 100')
    keys = owners.configured_keys()
    if keys is None:
        parser.error('Billing recovery storage is not configured')
    stripe.api_key = os.environ.get('STRIPE_API_KEY')
    if not stripe.api_key:
        parser.error('Stripe is not configured')
    more = backfill_page(keys, args.limit, apply=args.apply)
    print('More owners may remain.' if more else 'Reached the end of the owner scan.')


if __name__ == '__main__':
    main()
