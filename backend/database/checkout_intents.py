"""Provisional Stripe identity. The webhook alone links the billing customer for trial eligibility."""

from typing import Any
from uuid import uuid4

from google.cloud import firestore

from database._client import get_data_plane_firestore_client, run_transactional
from database.conversation_effect_fence import ConversationEffectFenced, require_active_account

CHECKOUT_INTENT_FIELD = 'stripe_checkout_intent'


class AccountChanged(Exception):
    pass


def intent(
    uid: str,
    billing_customer: str | None,
    *,
    previous: dict[str, Any] | None = None,
    customer: str | None = None,
    session: str | None = None,
    offer: str | None = None,
    key: str | None = None,
    expires_at: int | None = None,
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Reserve before Stripe I/O and publish only into the same, still-live profile."""
    client = firestore_client or get_data_plane_firestore_client()
    ref = client.collection('users').document(uid)

    @firestore.transactional
    def update(transaction: Any) -> dict[str, Any]:
        try:
            require_active_account(transaction, client, uid)
        except ConversationEffectFenced as error:
            raise AccountChanged from error
        snap = ref.get(field_paths=[CHECKOUT_INTENT_FIELD, 'stripe_customer_id'], transaction=transaction)
        data = snap.to_dict() or {}
        if not snap.exists or data.get('stripe_customer_id') != billing_customer:
            raise AccountChanged
        state = data.get(CHECKOUT_INTENT_FIELD) or {}
        if previous is None and state:
            # The previous customer's purchase may be complete even if a different
            # billing link has arrived. The caller must inspect it before rebinding.
            return state
        if previous is None or previous.get('billing_customer') != billing_customer:
            if previous is not None and previous != state:
                raise AccountChanged
            if previous is not None and state.get('customer') == billing_customer:
                state['billing_customer'] = billing_customer
            else:
                state = {'seed': uuid4().hex, 'customer': billing_customer, 'billing_customer': billing_customer}
        else:
            if state.get('seed') != previous['seed']:
                raise AccountChanged
            if session is None:
                # A timeout and a successful Customer.create can race. Both
                # callers must submit identical parameters under the same key.
                if state.get('customer_reserved') or state.get('session'):
                    return state
                state['customer_reserved'] = True
            elif state.get('customer') != customer:
                raise AccountChanged
            if state.get('session') not in (previous.get('session'), session):
                raise AccountChanged
            if session and state.get('session') == session:
                return state
            state.update(customer=customer, session=session, offer=offer, key=key, expires_at=expires_at)
        transaction.update(ref, {CHECKOUT_INTENT_FIELD: state})
        return state

    return run_transactional(client, update, transient=True)
