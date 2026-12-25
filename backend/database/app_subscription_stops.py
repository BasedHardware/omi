"""Orders to end the subscriptions of a marketplace app that is no longer offered.

One document per app in ``app_subscription_stops``. It is written together with the change that takes
the app away, so a Stripe outage can delay the stop but never lose it. ``next_try_at`` is set while work
is left and removed when it is done; ``utils.app_subscription_stops`` carries the orders out. When the app
comes back, the same document is opened again to take back the stops that have not taken effect yet.

Only a change made from now on writes an order: rejecting an app that is already rejected writes none.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from google.cloud.firestore_v1 import DELETE_FIELD, FieldFilter

from database._client import get_firestore_client

COLLECTION = 'app_subscription_stops'
REJECTED = 'rejected'
DELETED = 'deleted'
UNPUBLISHED = 'unpublished'
# An owner can hide an app for a short time. After this wait it counts as unpublished for good.
UNPUBLISHED_WAIT = timedelta(days=7)


def stop_ref(app_id: str, *, firestore_client: Any = None) -> Any:
    return (firestore_client or get_firestore_client()).collection(COLLECTION).document(app_id)


def sold_subscriptions(app: Mapping[str, Any]) -> bool:
    """Whether the app was ever sold; its price may have been removed since."""
    return bool(app.get('payment_product_id') or app.get('payment_link_id'))


def new_order(app: Mapping[str, Any], reason: str, *, now: Optional[datetime] = None) -> dict[str, Any]:
    """A complete order. It replaces an earlier one: everyone that one covered is covered again."""
    now = now or datetime.now(timezone.utc)
    due = now + UNPUBLISHED_WAIT if reason == UNPUBLISHED else now
    return {
        'reason': reason,
        'product_id': app.get('payment_product_id'),
        'requested_at': now,
        'due_at': due,
        'next_try_at': due,
        'attempts': 0,
        'last_error': None,
        'reoffered_at': None,
    }


def order_unpublished(app_id: str, app: Mapping[str, Any], *, firestore_client: Any = None) -> None:
    """Order the stop for an offered app its owner hides. It lapses if the app is public again when due."""
    if app.get('approved') and not app.get('private') and sold_subscriptions(app):
        stop_ref(app_id, firestore_client=firestore_client).set(new_order(app, UNPUBLISHED))


def order_deleted(app_id: str, app: Mapping[str, Any], *, firestore_client: Any = None) -> None:
    """Order the stop before an app goes away with its creator's account."""
    if sold_subscriptions(app):
        stop_ref(app_id, firestore_client=firestore_client).set(new_order(app, DELETED))


def offered_again() -> dict[str, Any]:
    """The fields that open an order again once its app is back. A pass still running for the stop loses its say."""
    now = datetime.now(timezone.utc)
    return {'reoffered_at': now, 'requested_at': now, 'due_at': now, 'next_try_at': now, 'attempts': 0}


def order_offered_again(app_id: str, app: Optional[Mapping[str, Any]], *, firestore_client: Any = None) -> None:
    """Open the order of an app its owner shows again. ``app`` is the record after that change."""
    if not app or not app.get('approved') or app.get('private') or not sold_subscriptions(app):
        return
    ref = stop_ref(app_id, firestore_client=firestore_client)
    if ref.get().exists:
        ref.update(offered_again())


def due_orders(now: datetime, limit: int = 50, *, firestore_client: Any = None) -> list[dict[str, Any]]:
    client = firestore_client or get_firestore_client()
    query = (
        client.collection(COLLECTION)
        .where(filter=FieldFilter('next_try_at', '<=', now))
        .order_by('next_try_at')
        .limit(limit)
    )
    return [{**(snapshot.to_dict() or {}), 'app_id': snapshot.id} for snapshot in query.stream()]


def _write_if_same(order: Mapping[str, Any], fields: dict[str, Any], firestore_client: Any) -> None:
    """Record a pass, unless a newer order replaced this one while it ran."""
    client = firestore_client or get_firestore_client()
    ref = stop_ref(order['app_id'], firestore_client=client)
    snapshot = ref.get()
    if not snapshot.exists or (snapshot.to_dict() or {}).get('requested_at') != order['requested_at']:
        return
    ref.update(fields, option=client.write_option(last_update_time=snapshot.update_time))


def retry_later(
    order: Mapping[str, Any], next_try_at: datetime, error: Optional[str], *, firestore_client: Any = None
) -> None:
    attempts = int(order.get('attempts') or 0) + 1 if error else 0
    _write_if_same(order, {'next_try_at': next_try_at, 'attempts': attempts, 'last_error': error}, firestore_client)


def finish(order: Mapping[str, Any], outcome: str, now: datetime, *, firestore_client: Any = None) -> None:
    fields = {'next_try_at': DELETE_FIELD, 'finished_at': now, 'outcome': outcome, 'attempts': 0, 'last_error': None}
    _write_if_same(order, fields, firestore_client)
