"""Serialize separate Checkout events for one account, independent of the event-id ledger."""

from datetime import datetime, timedelta, timezone

from google.cloud import firestore

from database._client import get_firestore_client, run_transactional

FIELD = 'stripe_checkout_state'
LEASE = timedelta(minutes=3)


class CheckoutBusy(Exception):
    pass


def require_owner(data: dict, token: str) -> dict:
    state = data.get(FIELD) or {}
    now = datetime.now(timezone.utc)
    if state.get('token') != token or state.get('lease_until', now) <= now:
        raise CheckoutBusy
    return state


def claim(uid: str, token: str, incoming: str, *, firestore_client=None) -> tuple[set[str], set[str]]:
    client = firestore_client or get_firestore_client()
    ref = client.collection('users').document(uid)

    @firestore.transactional
    def acquire(transaction):
        data = ref.get(field_paths=[FIELD], transaction=transaction).to_dict() or {}
        state = data.get(FIELD) or {}
        now = datetime.now(timezone.utc)
        if state.get('lease_until', now) > now and state.get('token') != token:
            raise CheckoutBusy
        # A stalled worker may never reach its subscription write. Its Stripe
        # subscription still needs reconciliation by the next lease holder.
        pending = set(state.get('pending', []))
        if state.get('subscription_id'):
            pending.add(state['subscription_id'])
        pending.add(incoming)
        state.update(token=token, lease_until=now + LEASE, pending=sorted(pending))
        transaction.update(ref, {FIELD: state})
        return pending - {incoming}, set(state.get('canceling', []))

    return run_transactional(client, acquire, transient=True)


def renew(uid: str, token: str, pending: set[str], canceling: set[str]) -> None:
    client = get_firestore_client()
    ref = client.collection('users').document(uid)

    @firestore.transactional
    def extend(transaction):
        data = ref.get(field_paths=[FIELD], transaction=transaction).to_dict() or {}
        state = require_owner(data, token)
        state['lease_until'] = datetime.now(timezone.utc) + LEASE
        if canceling:
            # Stripe cannot check a Firestore token. A takeover must never
            # promote a target of an in-flight cancellation, even after a timeout.
            state['canceling'] = sorted(set(state.get('canceling', [])) | canceling)
        state['pending'] = sorted(set(state['pending']) | pending)
        transaction.update(ref, {FIELD: state})

    run_transactional(client, extend, transient=True)


def finish(uid: str, token: str, completed: str | None, *, firestore_client=None) -> None:
    client = firestore_client or get_firestore_client()
    ref = client.collection('users').document(uid)

    @firestore.transactional
    def release(transaction):
        data = ref.get(field_paths=[FIELD], transaction=transaction).to_dict() or {}
        state = data.get(FIELD) or {}
        if state.get('released') == token:
            return
        require_owner(data, token)
        if completed:
            state = {'subscription_id': completed}
        else:
            state.pop('token')
            state.pop('lease_until')
        state['released'] = token
        transaction.update(ref, {FIELD: state})

    run_transactional(client, release, transient=True)
