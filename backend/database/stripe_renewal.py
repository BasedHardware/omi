"""An uncached, owner-fenced receipt for a paid period. Only a real subsequent payment advances the user row."""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from time import monotonic
from types import SimpleNamespace
from typing import Any

from google.cloud.firestore_v1 import transactional
from google.cloud.firestore_v1.transaction import Transaction

from config.plan_catalog import resolve_stripe_price_plan
from config.rollout_cohorts import valid_uid
from config.stripe_renewal import CAP, SWITCH, binding, digest, identifier, mapping, matches, recurring_price
from database import go_paid_release, stripe_checkout
from database._client import get_data_plane_firestore_client, run_transactional
from database.conversation_effect_fence import ConversationEffectFenced, require_active_account
from database.firestore_read_scope import request_read_budget
from database.firestore_tier_context import invalidate_subscription
from database.fsr_read_cache import writing
from models.users import Subscription
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

logger = logging.getLogger(__name__)
COLLECTION = 'stripe_verified_renewals'
STOPS = 'stripe_renewal_stops'
USER_FIELDS = ['stripe_customer_id', 'subscription', 'stripe_renewal_state', 'subscription_promo']


class _ReceiptBudget(ListReadBudget):
    def __init__(self, parent: ListReadBudget | None):
        self.parent = parent
        seconds = min(1.0, parent.remaining_seconds / 2) if parent else 1.0
        super().__init__(
            deadline_monotonic=monotonic() + seconds,
            # Standalone access reads the switch, receipt, deletion marker and user.
            max_documents=parent.remaining_documents if parent else 4,
            # A standalone read can commit after its fourth and final document.
            strict_documents=parent is not None,
            route='stripe_renewal',
        )

    def rollback_timeout(self) -> float:
        # A local timeout can leave a lock on the user needed by ordinary repair.
        return min(0.25, self.parent.rpc_timeout()) if self.parent else 0.25


@contextmanager
def _receipt_window(*, standalone: bool = False):
    """Charge GET for the reads, but keep a short optional RPC timeout local to the receipt."""
    parent = request_read_budget.get()
    if isinstance(parent, _ReceiptBudget) or (parent is None and not standalone):
        yield
        return
    if parent is not None:
        parent.check()
    child = _ReceiptBudget(parent)
    token = request_read_budget.set(child)
    try:
        yield
    except ListReadBudgetExhausted as error:
        raise TimeoutError('Renewal receipt unavailable') from error
    finally:
        request_read_budget.reset(token)
        if parent is not None:
            parent.charge(child.docs_scanned)


def _transaction(client: Any, body: Any, *, transient: bool = False):
    budget = request_read_budget.get()
    if not isinstance(budget, _ReceiptBudget):
        return run_transactional(client, body, transient=transient)

    # The SDK does not expose deadlines on Transaction._begin/_commit/_rollback.
    # Only this transaction gets a bounded transport. Never modify the shared client.
    tx = client.transaction(max_attempts=1)
    if isinstance(tx, Transaction):

        def bounded(method, timeout):
            def call(**kwargs):
                return method(**kwargs, timeout=timeout(), retry=None)

            return call

        api = client._firestore_api
        transport = SimpleNamespace(
            _database_string=client._database_string,
            _rpc_metadata=client._rpc_metadata,
            _firestore_api=SimpleNamespace(
                begin_transaction=bounded(api.begin_transaction, budget.rpc_timeout),
                commit=bounded(api.commit, budget.rpc_timeout),
                rollback=bounded(api.rollback, budget.rollback_timeout),
            ),
        )
        tx = Transaction(transport, max_attempts=1)
    return run_transactional(client, body, attempts=1, initial_transaction=tx)


def enabled(uid: str, *, retry_errors: bool = False) -> bool:
    if not binding() or not valid_uid(uid):
        return False
    try:
        with _receipt_window():
            return stripe_checkout.rollout(uid, SWITCH) in ('qa', 'canary', 'all')
    except Exception:
        logger.warning('stripe_renewal outcome=switch_unavailable')
        if retry_errors:
            raise
        return False


def _ref(client: Any, key: str) -> Any:
    return client.collection(COLLECTION).document(key)


def _blocked(transaction: Any, client: Any, keys: list[str]) -> bool:
    # Read the same keys a reversal writes so a concurrent enrollment retries.
    return any(client.collection(STOPS).document(key).get(transaction=transaction).exists for key in keys)


def _pending(transaction: Any, client: Any, ref: Any, uid: str, state: dict[str, Any], keys: list[str]) -> bool:
    # These references can revoke the old allowance but never establish a paid period.
    links = list(dict.fromkeys([*state.get('pending', []), *keys]))
    if len(links) > 2 or _blocked(transaction, client, keys):
        transaction.update(ref, {'stopped': True})
        return False
    transaction.update(ref, {'pending': links})
    for key in keys:
        transaction.set(_ref(client, key), {'uid': uid, 'target': ref.id, 'expires_at': state['expires_at']})
    return True


def _user(transaction: Any, client: Any, uid: str) -> dict[str, Any]:
    try:
        require_active_account(transaction, client, uid)
    except ConversationEffectFenced:
        return {}
    ref = client.collection('users').document(uid)
    return ref.get(field_paths=USER_FIELDS, transaction=transaction, retry=None, timeout=0.5).to_dict() or {}


@_receipt_window()
def check(
    uid: str, sid: str, end: int, *, claim: bool = False, due: int | None = None, firestore_client: Any | None = None
) -> dict[str, Any] | None:
    """Linearize eligibility, cancellation and deletion with a short lease for competing task/GET probes."""
    if not identifier(sid, 'sub') or type(end) is not int or not enabled(uid, retry_errors=due is not None):
        return None
    client = get_data_plane_firestore_client()
    if (
        firestore_client is not None
        and firestore_client is not client
        and (firestore_client.project, firestore_client._database) != (client.project, client._database)
    ):
        return None
    ref = _ref(client, digest(sid))

    @transactional
    def read(transaction: Any) -> dict[str, Any] | None:
        state = ref.get(transaction=transaction, retry=None, timeout=0.5).to_dict() or {}
        period = state.get('period') or {}
        if state.get('uid') != uid or period.get('end') != end or period.get('owner') != digest(uid):
            return None
        user = _user(transaction, client, uid)
        if not matches(user, uid, sid, period) or state.get('revision') != (user.get('stripe_renewal_state') or {}).get(
            'revision'
        ):
            return None
        now = int(time.time())
        if not claim or state.get('stopped') or now < state['due'] or now >= end + CAP:
            return state
        # A queued wake may beat the write of its new due. Once its own time
        # arrives it can take over an expired lease, but never replay an old wake.
        if due is not None and (due < state['due'] or due > now):
            return state
        if state.get('lease', 0) > now:
            return state
        lease = now + 30
        transaction.update(ref, {'lease': lease})
        return dict(state, lease=lease, claimed=True)

    return _transaction(client, read)


def access(uid: str, subscription: Subscription, *, firestore_client: Any = None) -> Subscription | None:
    """The receipt is never in the subscription cache. Even a warm request must pass the live switch."""
    end = subscription.current_period_end
    if not binding() or not end or time.time() >= end + CAP or not subscription.stripe_subscription_id:
        return None
    try:
        with _receipt_window(standalone=True):
            state = check(uid, subscription.stripe_subscription_id, end, firestore_client=firestore_client)
        if not state or state.get('stopped'):
            return None
        period = state['period']
        # The task deadline controls retries only. A delayed worker cannot
        # shorten or extend access after a confirmed Stripe read outage.
        deadline = end + CAP
        now = time.time()
        if (
            subscription.status == 'active'
            and not subscription.provider
            and not subscription.prepaid
            and not subscription.cancel_at_period_end
            and subscription.current_period_start == period['start']
            and subscription.plan == period['plan'] == resolve_stripe_price_plan(period['price'])
            and subscription.current_price_id in (None, period['price'])
            and type(state.get('failed_at')) is int
            and end <= state['failed_at'] <= now < deadline
            and state['failed_at'] < state['due'] <= deadline
        ):
            return subscription.with_renewal_access(period['price'], deadline)
    except Exception:
        logger.warning('stripe_renewal outcome=access_unavailable')
    return None


@_receipt_window()
def confirm(uid: str, sid: str, period: dict[str, Any], *, verified: bool, firestore_client: Any = None) -> bool:
    """Bind only to the identical live commercial row, or advance its proven contiguous same-price renewal."""
    if not enabled(uid):
        return False
    client = firestore_client or get_data_plane_firestore_client()
    ref = _ref(client, digest(sid))
    user_ref = client.collection('users').document(uid)

    @transactional
    def save(transaction: Any) -> bool:
        state = ref.get(transaction=transaction).to_dict() or {}
        prior = state.get('period') or {}
        user = _user(transaction, client, uid)
        now = int(time.time())
        if not period['start'] <= now < period['end'] or prior.get('end', 0) > period['end']:
            return False
        if prior.get('end') == period['end']:
            return verified and prior == period and not state.get('stopped') and matches(user, uid, sid, period)
        if prior and any(prior[k] != period[k] for k in ('owner', 'customer', 'subscription')):
            return False
        advance = not matches(user, uid, sid, period)
        revision = (user.get('stripe_renewal_state') or {}).get('revision')
        if advance and not (
            prior
            and not state.get('stopped')
            and state.get('revision') == revision
            and matches(user, uid, sid, prior)
            and prior['end'] == period['start']
            and all(prior[k] == period[k] for k in ('owner', 'customer', 'subscription', 'plan', 'price'))
            and prior['invoice'] != period['invoice']
            and prior['charge'] != period['charge']
        ):
            return False
        keys = [period['invoice'], period['charge']]
        if not verified:
            if advance:
                _pending(transaction, client, ref, uid, state, keys)
            return False
        # A reversal can stop the old receipt after the subscription webhook
        # advanced the user row but before a paid invoice's live read commits.
        if state.get('stopped') and any(key in state.get('pending', []) for key in keys):
            return False
        if _blocked(transaction, client, keys):
            if advance:
                transaction.update(ref, {'stopped': True})
            return False
        if advance:
            row = dict(
                user['subscription'],
                current_period_start=period['start'],
                current_period_end=period['end'],
                current_price_id=period['price'],
            )
            go_paid_release.owe_if_plan_changed(transaction, client, uid, user['subscription'], row)
            transaction.update(user_ref, {'subscription': row})
        expiry = datetime.fromtimestamp(period['end'] + CAP + 86400, timezone.utc)
        transaction.set(ref, dict(uid=uid, period=period, revision=revision, due=period['end'], expires_at=expiry))
        # A dispute may carry only a charge id. Include the erasure field on every hashed reference.
        for key in ('invoice', 'charge', 'customer'):
            transaction.set(_ref(client, period[key]), {'uid': uid, 'target': ref.id, 'expires_at': expiry})
        return True

    with writing('subscription_cache', uid):
        try:
            return _transaction(client, save, transient=True)
        finally:
            invalidate_subscription(uid)


@_receipt_window()
def finish(
    uid: str,
    sid: str,
    claimed: dict[str, Any],
    *,
    next_due: int | None = None,
    pending_invoice: str | None = None,
    firestore_client: Any = None,
) -> bool:
    """Commit one transient observation, or close the period. Late workers cannot revive a stopped receipt."""
    client = firestore_client or get_data_plane_firestore_client()
    ref = _ref(client, digest(sid))

    @transactional
    def save(transaction: Any) -> bool:
        state = ref.get(transaction=transaction).to_dict() or {}
        if state.get('period') != claimed['period'] or state.get('stopped'):
            return False
        if next_due is None:
            transaction.update(ref, {'stopped': True})
            return True
        if state.get('lease') != claimed['lease'] or state.get('due') != claimed['due']:
            return False
        now = int(time.time())
        period = state['period']
        user = _user(transaction, client, uid)
        if not (
            period['end'] <= now < next_due <= period['end'] + CAP
            and matches(user, uid, sid, period)
            and state.get('revision') == (user.get('stripe_renewal_state') or {}).get('revision')
        ):
            return False
        if pending_invoice:
            if type(state.get('failed_at')) is not int:
                return False
            if not _pending(transaction, client, ref, uid, state, [pending_invoice]):
                return False
        transaction.update(ref, {'due': next_due, 'failed_at': state.get('failed_at', now), 'lease': 0})
        return True

    return _transaction(client, save, transient=True)


def revoke(
    reference: object,
    *,
    snapshot: dict[str, Any] | None = None,
    uid: str | None = None,
    created: object = None,
    firestore_client: Any = None,
) -> None:
    """Apply a negative fact even if the webhook lacks owner metadata or the provider is unreachable."""
    if not binding() or not isinstance(reference, str) or not reference:
        return
    client = firestore_client or get_data_plane_firestore_client()
    key = digest(reference)

    @transactional
    def stop(transaction: Any) -> None:
        ref = _ref(client, key)
        state = ref.get(transaction=transaction).to_dict() or {}
        if not state and (identifier(reference, 'in') or identifier(reference, 'ch')):
            # A verified refund/dispute may precede the first link to its owner.
            # Only the opaque reference digest and an expiry are retained.
            rule = client.collection('ops_kill_switches').document(SWITCH).get(transaction=transaction).to_dict() or {}
            if rule.get('enabled') is True and rule.get('disabled', False) is False:
                expiry = datetime.fromtimestamp(int(time.time()) + 7 * 86400, timezone.utc)
                transaction.set(client.collection(STOPS).document(key), {'expires_at': expiry})
            return
        if 'target' in state:
            ref = _ref(client, state['target'])
            state = ref.get(transaction=transaction).to_dict() or {}
        period = state.get('period')
        if (
            not period
            or state.get('stopped')
            or key
            not in (
                period['subscription'],
                period['invoice'],
                period['charge'],
                period['customer'],
                *state.get('pending', []),
            )
        ):
            return
        if type(created) is int and created < period['start']:
            return
        if uid is not None and period['owner'] != digest(uid):
            return
        if snapshot is not None:
            owner = mapping(snapshot.get('metadata')).get('uid')
            if (
                isinstance(owner, str)
                and recurring_price(snapshot, owner) == period['price']
                and digest(snapshot['id']) == period['subscription']
                and digest(owner) == period['owner']
                and digest(snapshot['customer']) == period['customer']
            ):
                return
        transaction.update(ref, {'stopped': True})

    run_transactional(client, stop, transient=True)
