"""Serialize separate Checkout events for one account, independent of the event-id ledger, and list the
checkouts an account still waits for."""

from datetime import datetime, timedelta, timezone

from google.cloud import firestore

from config.refactor_modes import cohort_bucket, uid_digest
from database._client import get_data_plane_firestore_client, get_firestore_client, run_transactional
from database.fsr_read_cache import user_snapshot
from models.stripe_subscription_write import open_checkouts

FIELD = 'stripe_checkout_state'
INTENT_FIELD = 'stripe_checkout_intent'
OPEN_FIELD = 'stripe_open_checkouts'
LEASE = timedelta(minutes=3)


def rollout(uid: str, document: str) -> str:
    """Read one live billing rule. The caller handles unavailable reads as legacy."""
    record = (
        get_data_plane_firestore_client()
        .collection('ops_kill_switches')
        .document(document)
        .get(retry=None, timeout=0.25)
    )
    rule = record.to_dict() or {}
    if not uid or rule.get('enabled') is not True or rule.get('disabled', False) is not False:
        return 'legacy'
    percent = rule.get('percent', 0)
    digests = rule.get('qa_uid_sha256s', [])
    if type(percent) is not int or percent not in (0, 10, 100) or not isinstance(digests, list):
        return 'legacy'
    if not all(isinstance(d, str) and len(d) == 64 and all(c in '0123456789abcdef' for c in d) for d in digests):
        return 'legacy'
    if uid_digest(uid) in digests:
        return 'qa'
    if percent == 100:
        return 'all'
    if percent == 10 and cohort_bucket(uid, document) < 10:
        return 'canary'
    return 'legacy'


def pending_sessions(uid: str) -> list[str]:
    """The checkouts to look up for this account, newest first. Shares the request's user read."""
    data = user_snapshot(uid, get_firestore_client(), [INTENT_FIELD, OPEN_FIELD]).to_dict() or {}
    return open_checkouts(data)[::-1]


def close_session(uid: str, session: str) -> None:
    """This session can no longer become a first purchase: nobody asks Stripe about it again."""
    get_firestore_client().collection('users').document(uid).update({OPEN_FIELD: firestore.ArrayRemove([session])})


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
