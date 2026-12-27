"""Payment-only trial records. No account index or user subcollection."""

from datetime import datetime
from typing import Any

from google.cloud import firestore

from database._client import get_firestore_client, run_transactional


def stage(checkout_key: str, data: dict[str, Any], *, firestore_client: Any = None) -> None:
    client = firestore_client or get_firestore_client()
    client.collection('trial_offer_records').document(checkout_key).create(data)


def pending(checkout_key: str, *, firestore_client: Any = None) -> dict[str, Any] | None:
    client = firestore_client or get_firestore_client()
    return client.collection('trial_offer_records').document(checkout_key).get().to_dict()


def expire(checkout_key: str, *, firestore_client: Any = None) -> None:
    client = firestore_client or get_firestore_client()
    ref = client.collection('trial_offer_records').document(checkout_key)

    @firestore.transactional
    def discard(tx: Any) -> None:
        if ref.get(transaction=tx).exists:
            tx.delete(ref)

    run_transactional(client, discard, transient=True)


def confirm(
    key: str,
    payment_key: str,
    expires_at: datetime,
    *,
    checkout_key: str | None = None,
    terms: dict[str, Any] | None = None,
    provider: str = 'stripe',
    store_offer: dict[str, Any] | None = None,
    firestore_client: Any = None,
) -> None:
    """Consume the matching Checkout once. Renewals only extend existing records."""
    client = firestore_client or get_firestore_client()
    collection = client.collection('trial_offer_records')
    ref = collection.document(key)

    @firestore.transactional
    def update(tx: Any) -> None:
        row = ref.get(transaction=tx).to_dict()
        if row:
            if row['payment_key'] == payment_key and expires_at > row['expires_at']:
                tx.update(ref, {'expires_at': expires_at})
            return
        data: dict[str, Any]
        if checkout_key:
            checkout = collection.document(checkout_key)
            staged = checkout.get(transaction=tx).to_dict()
            if not staged or staged.get('record_key') != key:
                raise ValueError('unmatched checkout')
            data = {
                'offer': staged['offer'],
                'stripe_submit_message': staged['stripe_submit_message'],
                'stripe_terms': terms,
            }
            tx.delete(checkout)
        elif store_offer:
            data = {'offer': store_offer}
        else:
            return
        tx.create(ref, {**data, 'provider': provider, 'payment_key': payment_key, 'expires_at': expires_at})

    run_transactional(client, update, transient=True)
