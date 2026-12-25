"""Provisional Stripe identity. Only a completed purchase links the billing customer: its webhook, or the
app-open repair that reads the same completed session (utils/checkout_repair.py)."""

from typing import Any
from uuid import uuid4

from google.cloud import firestore

from config.refactor_modes import cohort_bucket, uid_digest

from database._client import get_data_plane_firestore_client, run_transactional
from database.conversation_effect_fence import ConversationEffectFenced, require_active_account
from models.stripe_subscription_write import open_checkouts

CHECKOUT_INTENT_FIELD = 'stripe_checkout_intent'
OPEN_CHECKOUTS_FIELD = 'stripe_open_checkouts'
MAX_OPEN_CHECKOUTS = 5


class AccountChanged(Exception):
    pass


def remember(uid: str, session: str, *, settled: str | None = None, firestore_client: Any = None) -> str | None:
    """List a first checkout so app open can find its purchase. ``settled`` leaves the list in the same write.

    A full list is left as it is and its oldest session returned: the caller settles that one at Stripe first."""
    client = firestore_client or get_data_plane_firestore_client()
    ref = client.collection('users').document(uid)

    @firestore.transactional
    def save(transaction: Any) -> str | None:
        require_active_account(transaction, client, uid)
        snap = ref.get(field_paths=[CHECKOUT_INTENT_FIELD, OPEN_CHECKOUTS_FIELD], transaction=transaction)
        kept = [known for known in open_checkouts(snap.to_dict() or {}) if known not in (session, settled)]
        if len(kept) >= MAX_OPEN_CHECKOUTS:
            return kept[0]
        transaction.update(ref, {OPEN_CHECKOUTS_FIELD: [*kept, session]})
        return None

    return run_transactional(client, save, transient=True)


def rollout(uid: str) -> str:
    """Fresh ops kill read per purchase. Missing, disabled and malformed rules select legacy."""
    snapshot = (
        get_data_plane_firestore_client()
        .collection('ops_kill_switches')
        .document('stripe_checkout_guard')
        .get(retry=None, timeout=0.25)
    )
    rule = snapshot.to_dict() or {}
    percent = rule.get('percent', 0)
    qa = rule.get('qa_uid_sha256s', [])
    if rule.get('enabled') is not True or rule.get('disabled', False) is not False:
        return 'legacy'
    if not isinstance(qa, list) or type(percent) is not int or percent not in (0, 10, 100):
        return 'legacy'
    if uid_digest(uid) in qa:
        return 'qa'
    if percent == 100:
        return 'all'
    if percent == 10 and cohort_bucket(uid, 'stripe_checkout_guard') < 10:
        return 'canary'
    return 'legacy'


def intent(
    uid: str,
    billing_customer: str | None,
    *,
    previous: dict[str, Any] | None = None,
    validate_only: bool = False,
    customer: str | None = None,
    session: str | None = None,
    expires_at: int | None = None,
    attempt: str | None = None,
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
        if validate_only:
            if not state or state != previous:
                raise AccountChanged
            return state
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
            state.update(customer=customer, session=session, expires_at=expires_at)
            if session:
                state.update(attempt=attempt, published_at=firestore.SERVER_TIMESTAMP)
        transaction.update(ref, {CHECKOUT_INTENT_FIELD: state})
        return state

    return run_transactional(client, update, transient=True)
