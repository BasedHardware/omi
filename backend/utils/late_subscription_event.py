"""Late Stripe subscription deliveries (#27851, #27886).

Stripe does not deliver subscription events in order and retries a failed delivery for days, so a
webhook can carry a snapshot older than the one already applied. The webhook compares such an event
with what Stripe reports now: status (#27851) and, for a still-live subscription, the plan price,
period end and scheduled cancellation (#27886). Paid snapshots—including canceled snapshots that
project paid-through grace—are ignored when Stripe definitively reports the subscription does not
exist (``resource_missing``), when the snapshot lacks a valid subscription id, when Stripe's live
subscription belongs to another id or customer, or when a canceled snapshot disagrees with Stripe's
authoritative canceled subscription. BILLING_STALE_SUBSCRIPTION_EVENT_GUARD=false restores
last-delivery-wins.
"""

import logging
from typing import Any

import stripe
from prometheus_client import Counter

from config.refactor_modes import default_on
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

GUARD = 'BILLING_STALE_SUBSCRIPTION_EVENT_GUARD'
LIVE_PAID_STATUSES = ('active', 'trialing')
_GUARDED_STATUSES = (*LIVE_PAID_STATUSES, 'canceled')

_IGNORE_REASONS = ('resource_missing', 'missing_id', 'owner_mismatch', 'canceled_mismatch')
MISSING_SUBSCRIPTION_IGNORED = Counter(
    'omi_billing_missing_subscription_ignored_total',
    'Paid subscription webhook snapshots ignored after live Stripe verification.',
    ['reason'],
)
for _reason in _IGNORE_REASONS:
    MISSING_SUBSCRIPTION_IGNORED.labels(reason=_reason)


def guard_enabled() -> bool:
    return default_on(GUARD)


def _safe_id(value: object) -> str:
    return ''.join(ch for ch in str(value) if ch >= ' ' and ch != '\x7f')[:128]


def _fail_open(reason: str, message: str, *args) -> None:
    """The guard did not run: the event is applied as before (last delivery wins)."""
    logger.warning(message, *args)
    record_fallback(
        component='webhook',
        from_mode='late_subscription_event_guard',
        to_mode='apply_event',
        reason=reason,
        outcome='degraded',
        log=logger,
    )


def _ignore_snapshot(reason: str, subscription_id: object) -> dict:
    """Return a non-live terminal marker so the webhook ignores the paid snapshot."""
    MISSING_SUBSCRIPTION_IGNORED.labels(reason=reason).inc()
    if reason == 'missing_id':
        logger.warning('Ignoring paid subscription snapshot without a valid subscription id')
    else:
        logger.warning(
            'Ignoring paid subscription snapshot for %s: live verification refused (%s)',
            _safe_id(subscription_id),
            reason,
        )
    return {
        'id': subscription_id if isinstance(subscription_id, str) else '',
        'status': reason,
    }


def _paid_shape(stripe_sub: dict) -> tuple:
    """items[0].price.id, current_period_end, cancel_at_period_end, cancel_at: the
    fields a paid snapshot carries that must not move backwards once a later
    snapshot has landed."""
    items = (stripe_sub.get('items') or {}).get('data') or []
    price_id = (items[0].get('price') or {}).get('id') if items else None
    return (
        price_id,
        stripe_sub.get('current_period_end'),
        stripe_sub.get('cancel_at_period_end'),
        stripe_sub.get('cancel_at'),
    )


def _discount_ids(stripe_sub: dict) -> set[str]:
    ids: set[str] = set()
    disc = stripe_sub.get('discount')
    if isinstance(disc, dict):
        if isinstance(disc.get('id'), str) and disc['id']:
            ids.add(disc['id'])
        coupon = disc.get('coupon')
        if isinstance(coupon, dict) and isinstance(coupon.get('id'), str) and coupon['id']:
            ids.add(f"coupon:{coupon['id']}")
    for entry in stripe_sub.get('discounts') or ():
        if isinstance(entry, str) and entry:
            ids.add(entry)
        elif isinstance(entry, dict):
            if isinstance(entry.get('id'), str) and entry['id']:
                ids.add(entry['id'])
            coupon = entry.get('coupon')
            if isinstance(coupon, dict) and isinstance(coupon.get('id'), str) and coupon['id']:
                ids.add(f"coupon:{coupon['id']}")
            src = entry.get('source')
            if isinstance(src, dict) and isinstance(src.get('coupon'), str) and src['coupon']:
                ids.add(f"coupon:{src['coupon']}")
    return ids


def _canceled_snapshot_matches_live(stripe_sub: dict, live: dict) -> bool:
    """Verify a canceled paid-through-grace snapshot matches Stripe's canceled subscription."""
    if _paid_shape(stripe_sub)[:2] != _paid_shape(live)[:2]:
        return False

    event_inv = stripe_sub.get('latest_invoice')
    live_inv = live.get('latest_invoice')
    if isinstance(event_inv, dict):
        if not isinstance(live_inv, dict):
            return False
        if (
            event_inv.get('id') != live_inv.get('id')
            or event_inv.get('status') != live_inv.get('status')
            or event_inv.get('amount_paid') != live_inv.get('amount_paid')
            or event_inv.get('total') != live_inv.get('total')
        ):
            return False
    elif isinstance(event_inv, str) and isinstance(live_inv, str) and event_inv != live_inv:
        return False

    event_has_discount = bool(stripe_sub.get('discount')) or bool(stripe_sub.get('discounts'))
    live_has_discount = bool(live.get('discount')) or bool(live.get('discounts'))
    if event_has_discount and not live_has_discount:
        return False
    event_disc_ids = _discount_ids(stripe_sub)
    live_disc_ids = _discount_ids(live)
    if event_disc_ids and live_disc_ids and not (event_disc_ids & live_disc_ids):
        return False
    return True


def resolve_stale_paid_snapshot(stripe_sub: dict) -> dict | None:
    """The live Stripe subscription (Stripe IO; call off the event loop) when the
    event's paid snapshot is stale or refused: Stripe no longer reports it
    active/trialing (#27851), Stripe definitively reports the subscription does
    not exist (``resource_missing``), the paid snapshot lacks a valid id, the
    live object belongs to a different id or customer, a canceled paid-through
    snapshot disagrees with Stripe's canceled subscription, or Stripe reports it
    live but disagrees with the event on ``_paid_shape`` (#27886).

    None means apply the event as delivered: the guard does not apply, the event
    matches live (including a verified canceled paid-through-grace snapshot), or
    the live read failed transiently or returned an unusable shape (fail open -
    today's last-delivery-wins).
    """
    event_status = stripe_sub.get('status')
    if event_status not in _GUARDED_STATUSES:
        return None
    subscription_id = stripe_sub.get('id')
    if not isinstance(subscription_id, str) or not subscription_id.strip():
        return _ignore_snapshot('missing_id', subscription_id)
    try:
        raw: Any = stripe.Subscription.retrieve(subscription_id)
        live: Any = raw.to_dict() if hasattr(raw, 'to_dict') else raw
    except stripe.InvalidRequestError as e:
        if getattr(e, 'code', None) == 'resource_missing' and getattr(e, 'http_status', None) == 404:
            return _ignore_snapshot('resource_missing', subscription_id)
        return _fail_open(
            'unavailable',
            'Late subscription event check skipped for %s: %s',
            _safe_id(subscription_id),
            type(e).__name__,
        )
    except Exception as e:
        return _fail_open(
            'unavailable',
            'Late subscription event check skipped for %s: %s',
            _safe_id(subscription_id),
            type(e).__name__,
        )
    if not isinstance(live, dict):
        return _fail_open(
            'malformed_doc',
            'Late subscription event check skipped for %s: live object malformed',
            _safe_id(subscription_id),
        )
    live_customer, event_customer = live.get('customer'), stripe_sub.get('customer')
    if live.get('id') != subscription_id or (
        isinstance(live_customer, str) and live_customer and event_customer != live_customer
    ):
        return _ignore_snapshot('owner_mismatch', subscription_id)
    live_status = live.get('status')
    if not isinstance(live_status, str):
        return _fail_open(
            'malformed_doc',
            'Late subscription event check skipped for %s: live status malformed',
            _safe_id(subscription_id),
        )
    if event_status == 'canceled':
        if live_status in LIVE_PAID_STATUSES:
            return live
        if live_status != 'canceled':
            return live
        if not _canceled_snapshot_matches_live(stripe_sub, live):
            return _ignore_snapshot('canceled_mismatch', subscription_id)
        return None
    if live_status not in LIVE_PAID_STATUSES:
        return live
    return live if _paid_shape(stripe_sub) != _paid_shape(live) else None
