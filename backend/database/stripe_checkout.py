"""Serialize separate Checkout events for one account, independent of the event-id ledger."""

from datetime import datetime, timedelta, timezone

from google.cloud import firestore

from database._client import get_firestore_client, run_transactional

FIELD = 'stripe_checkout_state'


class CheckoutBusy(Exception):
    pass


def claim(uid: str, token: str, *, firestore_client=None) -> str | None:
    client = firestore_client or get_firestore_client()
    ref = client.collection('users').document(uid)

    @firestore.transactional
    def acquire(transaction):
        data = ref.get(field_paths=[FIELD], transaction=transaction).to_dict() or {}
        state = data.get(FIELD) or {}
        now = datetime.now(timezone.utc)
        if state.get('lease_until', now) > now and state.get('token') != token:
            raise CheckoutBusy
        # The previous completion survives customer.subscription.created overwriting the plan.
        previous = state.get('subscription_id')
        state = {'subscription_id': previous, 'token': token, 'lease_until': now + timedelta(minutes=3)}
        transaction.update(ref, {FIELD: state})
        return previous

    return run_transactional(client, acquire, transient=True)


def finish(uid: str, token: str, completed: str | None, *, firestore_client=None) -> None:
    client = firestore_client or get_firestore_client()
    ref = client.collection('users').document(uid)

    @firestore.transactional
    def release(transaction):
        data = ref.get(field_paths=[FIELD], transaction=transaction).to_dict() or {}
        state = data.get(FIELD) or {}
        if state.get('token') != token:
            raise CheckoutBusy
        transaction.update(ref, {FIELD: {'subscription_id': completed or state.get('subscription_id')}})

    run_transactional(client, release, transient=True)
