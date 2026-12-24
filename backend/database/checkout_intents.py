"""Provisional Stripe identity. The webhook alone links the billing customer for trial eligibility."""

from typing import Any
from uuid import uuid4

from google.cloud import firestore

from database._client import get_firestore_client, run_transactional
from database.account_deletion_marker import account_deletion_blocks_user_work

FIELD = 'stripe_checkout_intent'


class AccountChanged(Exception):
    pass


def intent(
    uid: str,
    billing_customer: str | None,
    *,
    previous: dict[str, Any] | None = None,
    customer: str | None = None,
    session: str | None = None,
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Reserve before Stripe I/O and publish only into the same, still-live profile."""
    if account_deletion_blocks_user_work(uid, firestore_client=firestore_client, fresh=True):
        raise AccountChanged
    client = firestore_client or get_firestore_client()
    ref = client.collection('users').document(uid)

    @firestore.transactional
    def update(transaction: Any) -> dict[str, Any]:
        snap = ref.get(field_paths=[FIELD, 'stripe_customer_id'], transaction=transaction)
        data = snap.to_dict() or {}
        if not snap.exists or data.get('stripe_customer_id') != billing_customer:
            raise AccountChanged
        state = data.get(FIELD) or {}
        if previous is None:
            if state and state.get('billing_customer') == billing_customer:
                return state
            state = {'seed': uuid4().hex, 'customer': billing_customer, 'billing_customer': billing_customer}
        else:
            if state.get('seed') != previous['seed'] or state.get('customer') not in (None, customer):
                raise AccountChanged
            if session is None and state.get('customer') == customer:
                # A concurrent creator may already have published its Checkout.
                return state
            if state.get('session') not in (previous.get('session'), session):
                raise AccountChanged
            if state.get('session') == session and state.get('customer') == customer:
                return state
            state.update(customer=customer, session=session)
        transaction.update(ref, {FIELD: state})
        return state

    return run_transactional(client, update, transient=True)
