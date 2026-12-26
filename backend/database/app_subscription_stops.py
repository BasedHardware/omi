"""Orders to end the subscriptions of a marketplace app that is no longer offered.

One document per app in ``app_subscription_stops``. It is written together with the change that takes
the app away, so a Stripe outage can delay the stop but never lose it. ``next_try_at`` is set while work
is left and removed when it is done; ``utils.app_subscription_stops`` carries the orders out. When the app
comes back, the same document is opened again to restore only its checkout link.

Only a change made from now on writes an order: rejecting an app that is already rejected writes none.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud.firestore_v1 import DELETE_FIELD, FieldFilter

from database._client import get_firestore_client

COLLECTION = 'app_subscription_stops'
REJECTED = 'rejected'
DELETED = 'deleted'
UNPUBLISHED = 'unpublished'
# An owner can hide an app for a short time. After this wait it counts as unpublished for good.
UNPUBLISHED_WAIT = timedelta(days=7)
# Long enough for a cancellation, or a pass for the previous order, that was already running to finish.
SETTLE = timedelta(minutes=2)
# How long one process keeps an order to itself. A process that dies leaves the order to the others after this.
CLAIM = timedelta(minutes=10)


def stop_ref(app_id: str, *, firestore_client: Any = None) -> Any:
    return (firestore_client or get_firestore_client()).collection(COLLECTION).document(app_id)


def sold_subscriptions(app: Mapping[str, Any]) -> bool:
    """Whether the app was ever sold; its price may have been removed since."""
    return bool(app.get('payment_product_id') or app.get('payment_link_id'))


def _open(now: datetime, due: datetime) -> dict[str, Any]:
    return {
        'requested_at': now,
        'next_try_at': due,
        'first_done_at': None,
        'attempts': 0,
        'last_error': None,
        'changes': {},
        'checked': [],
        'deferred': [],
        'pending': [],
        'stop_before': None,
    }


def new_order(app: Mapping[str, Any], reason: str, *, now: Optional[datetime] = None) -> dict[str, Any]:
    """A complete order. It replaces an earlier one: everyone that one covered is covered again."""
    now = now or datetime.now(timezone.utc)
    due = now + (UNPUBLISHED_WAIT if reason == UNPUBLISHED else SETTLE)
    return {
        'reason': reason,
        'product_id': app.get('payment_product_id'),
        'reoffered_at': None,
        **_open(now, due),
    }


def order_unpublished(app_id: str, app: Mapping[str, Any], *, firestore_client: Any = None) -> None:
    """Order the stop for an app its owner hides, also while it is in review. It lapses if the app is shown again."""
    if app.get('private') or app.get('status') == 'rejected' or not sold_subscriptions(app):
        return
    ref = stop_ref(app_id, firestore_client=firestore_client)
    current = ref.get().to_dict() or {}
    if (
        current.get('next_try_at')
        and current.get('reason') != UNPUBLISHED
        and (not current.get('reoffered_at') or current.get('pending') or current.get('stop_before'))
    ):
        return  # a rejection still being carried out is not put off by a week
    ref.set(new_order(app, UNPUBLISHED))


def order_deleted(app_id: str, app: Mapping[str, Any], *, firestore_client: Any = None) -> None:
    """Order the stop before an app goes away with its creator's account."""
    if sold_subscriptions(app):
        stop_ref(app_id, firestore_client=firestore_client).set(new_order(app, DELETED))


def offered_again(current: Mapping[str, Any]) -> dict[str, Any]:
    """The fields that open an order again once its app is back. A pass still running for the stop loses its say."""
    now = datetime.now(timezone.utc)
    fields = _open(now, now + SETTLE)
    if current.get('next_try_at'):
        # Reopening checkout does not release purchases from an unfinished stop.
        for key in ('pending', 'checked', 'deferred', 'changes'):
            if key in current:
                fields[key] = current[key]
        if current.get('reason') != UNPUBLISHED or current.get('pending') or current.get('first_done_at'):
            fields['stop_before'] = current.get('stop_before') or now
    return {'reoffered_at': now, **fields}


def follow_review_decision(tx: Any, client: Any, app_id: str, app: Mapping[str, Any], approved: bool) -> None:
    """Stage the billing decision before the first app write so the transaction can still read the order."""
    if not sold_subscriptions(app):
        return
    ref = stop_ref(app_id, firestore_client=client)
    if not approved:
        if app.get('status') != 'rejected':
            tx.set(ref, new_order(app, REJECTED))
    elif not app.get('private'):
        snapshot = ref.get(transaction=tx)
        if snapshot.exists:
            tx.update(ref, offered_again(snapshot.to_dict() or {}))


def order_offered_again(app_id: str, app: Optional[Mapping[str, Any]], *, firestore_client: Any = None) -> None:
    """Open the order of an app its owner shows again. ``app`` is the record after that change."""
    if not app or not app.get('approved') or app.get('private') or not sold_subscriptions(app):
        return
    ref = stop_ref(app_id, firestore_client=firestore_client)
    client = firestore_client or get_firestore_client()
    while True:
        snapshot = ref.get()
        if not snapshot.exists:
            return
        try:
            ref.update(
                offered_again(snapshot.to_dict() or {}),
                option=client.write_option(last_update_time=snapshot.update_time),
            )
            return
        except FailedPrecondition:
            continue


def look_again(app_id: str, *, firestore_client: Any = None) -> None:
    """Something changed at Stripe that a pass may have missed: a price edit made a new payment link, or a stop
    landed after the app was back. A pass that is running looks once more; an order that waits for its first
    look is not brought forward."""
    client = firestore_client or get_firestore_client()
    ref = stop_ref(app_id, firestore_client=client)
    while True:
        snapshot = ref.get()
        if not snapshot.exists:
            return
        order, now = snapshot.to_dict() or {}, datetime.now(timezone.utc)
        fields: dict[str, Any] = {'look_again_at': now}
        if not order.get('next_try_at'):
            fields.update(_open(now, now))
        elif order.get('first_done_at'):
            fields.update(first_done_at=None, next_try_at=now + SETTLE)
        try:
            ref.update(fields, option=client.write_option(last_update_time=snapshot.update_time))
            return
        except FailedPrecondition:
            continue  # a pass wrote just now
        except NotFound:
            return


def due_orders(now: datetime, limit: int = 50, *, firestore_client: Any = None) -> list[dict[str, Any]]:
    client = firestore_client or get_firestore_client()
    query = (
        client.collection(COLLECTION)
        .where(filter=FieldFilter('next_try_at', '<=', now))
        .order_by('next_try_at')
        .limit(limit)
    )
    return [
        {**(snapshot.to_dict() or {}), 'app_id': snapshot.id, 'version': snapshot.update_time}
        for snapshot in query.stream()
    ]


def claim(order: Mapping[str, Any], now: datetime, *, firestore_client: Any = None) -> bool:
    """Take a due order. Every backend process runs the timer; exactly one of them gets each order."""
    client = firestore_client or get_firestore_client()
    try:
        stop_ref(order['app_id'], firestore_client=client).update(
            {'next_try_at': now + CLAIM}, option=client.write_option(last_update_time=order['version'])
        )
    except (FailedPrecondition, NotFound):
        return False
    return True


def is_current(order: Mapping[str, Any], *, firestore_client: Any = None) -> bool:
    """Whether no newer decision about the app replaced this order."""
    snapshot = stop_ref(order['app_id'], firestore_client=firestore_client).get()
    return (snapshot.to_dict() or {}).get('requested_at') == order['requested_at']


def _write_if_same(order: Mapping[str, Any], fields: dict[str, Any], firestore_client: Any) -> None:
    """Record a pass, unless a newer order replaced this one while it ran."""
    client = firestore_client or get_firestore_client()
    ref = stop_ref(order['app_id'], firestore_client=client)
    snapshot = ref.get()
    current = snapshot.to_dict() or {}
    if not snapshot.exists or current.get('requested_at') != order['requested_at']:
        return
    if current.get('look_again_at') != order.get('look_again_at'):
        kept = {name: fields[name] for name in ('changes', 'unlabelled') if name in fields}
        fields = {**kept, 'next_try_at': datetime.now(timezone.utc)}
    try:
        ref.update(fields, option=client.write_option(last_update_time=snapshot.update_time))
    except (FailedPrecondition, NotFound):
        return  # the newer order was written just now


def try_again(order: Mapping[str, Any], fields: dict[str, Any], *, firestore_client: Any = None) -> None:
    """Keep the order open; ``fields`` holds the next time and what this pass did."""
    _write_if_same(order, fields, firestore_client)


def finish(order: Mapping[str, Any], fields: dict[str, Any], now: datetime, *, firestore_client: Any = None) -> None:
    done = {'next_try_at': DELETE_FIELD, 'finished_at': now, 'attempts': 0, 'last_error': None}
    _write_if_same(order, {**fields, **done}, firestore_client)
