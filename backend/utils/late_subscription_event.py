"""Late Stripe subscription deliveries (#27851, #27886).

Stripe does not deliver subscription events in order and retries a failed delivery for days, so a
webhook can carry a snapshot older than the one already applied. The webhook compares such an event
with what Stripe reports now: status (#27851) and, for a still-live subscription, the plan price,
period end and scheduled cancellation (#27886). Paid snapshots—including canceled snapshots that
project paid-through grace—are ignored when Stripe definitively reports the subscription does not
exist (``resource_missing``), when the snapshot lacks a valid subscription id, when Stripe's live
subscription belongs to another id or customer, or when a canceled snapshot does not qualify for
matching paid-through grace against Stripe's live subscription.
BILLING_STALE_SUBSCRIPTION_EVENT_GUARD=false restores last-delivery-wins.
"""

import logging
import time
from typing import Any

import stripe
from prometheus_client import Counter

from config.refactor_modes import default_on
from utils import cancel_grace, cancel_grace_reads
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

GUARD = 'BILLING_STALE_SUBSCRIPTION_EVENT_GUARD'
LIVE_PAID_STATUSES = ('active', 'trialing')
_GUARDED_STATUSES = (*LIVE_PAID_STATUSES, 'canceled')
_GRACE_METADATA_KEYS = ('prepaid_code_redemption', 'prepaid_days', 'shopify_order', 'manual_extension')

MISSING_SUBSCRIPTION_IGNORED = Counter(
    'omi_billing_missing_subscription_ignored_total',
    'Paid subscription webhook snapshots ignored after live Stripe verification.',
    ['reason'],
)
_IGNORE_COUNTERS = {
    'resource_missing': MISSING_SUBSCRIPTION_IGNORED.labels(reason='resource_missing'),
    'missing_id': MISSING_SUBSCRIPTION_IGNORED.labels(reason='missing_id'),
    'owner_mismatch': MISSING_SUBSCRIPTION_IGNORED.labels(reason='owner_mismatch'),
    'canceled_mismatch': MISSING_SUBSCRIPTION_IGNORED.labels(reason='canceled_mismatch'),
}


def guard_enabled() -> bool:
    return default_on(GUARD)


def _safe_id(value: object) -> str:
    return ''.join(ch for ch in str(value) if ch >= ' ' and ch not in ('\x7f', '\x85', '\u2028', '\u2029'))[:128]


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
    """Return a non-live marker so the webhook ignores the paid snapshot."""
    _IGNORE_COUNTERS[reason].inc()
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
        'refusal_reason': reason,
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


def _discount_specs(stripe_sub: dict) -> set[tuple[str | None, Any]]:
    """``(coupon_id, end)`` pairs from inline discount objects on ``stripe_sub``."""
    specs: set[tuple[str | None, Any]] = set()
    entries: list[Any] = []
    if isinstance(stripe_sub.get('discount'), dict):
        entries.append(stripe_sub['discount'])
    for entry in stripe_sub.get('discounts') or ():
        if isinstance(entry, dict):
            entries.append(entry)
    for entry in entries:
        coupon = entry.get('coupon')
        cid = coupon.get('id') if isinstance(coupon, dict) and isinstance(coupon.get('id'), str) else None
        if cid is None:
            src = entry.get('source')
            if isinstance(src, dict) and isinstance(src.get('coupon'), str):
                cid = src['coupon']
        specs.add((cid, entry.get('end')))
    return specs


def _verify_canceled_grace_against_live(stripe_sub: dict, live: dict, subscription_id: str) -> dict | None:
    """Confirm a canceled paid-through-grace snapshot against Stripe's live canceled subscription."""
    try:
        live_graced = cancel_grace_reads.with_discounts(live)
    except Exception as e:
        return _fail_open(
            'unavailable',
            'Late subscription event cancel grace check skipped for %s: %s',
            _safe_id(subscription_id),
            type(e).__name__,
        )

    event_meta = stripe_sub.get('metadata') or {}
    live_meta = live_graced.get('metadata') or {}
    if (
        _paid_shape(stripe_sub)[:2] != _paid_shape(live_graced)[:2]
        or stripe_sub.get('trial_end') != live_graced.get('trial_end')
        or stripe_sub.get('start_date') != live_graced.get('start_date')
        or stripe_sub.get('ended_at') != live_graced.get('ended_at')
        or stripe_sub.get('canceled_at') != live_graced.get('canceled_at')
        or not (_discount_specs(stripe_sub) <= _discount_specs(live_graced))
        or any(event_meta.get(key) != live_meta.get(key) for key in _GRACE_METADATA_KEYS)
    ):
        return _ignore_snapshot('canceled_mismatch', subscription_id)

    event_inv = stripe_sub.get('latest_invoice')
    live_inv = live_graced.get('latest_invoice')
    if isinstance(event_inv, dict):
        if not isinstance(live_inv, dict) or (
            event_inv.get('id') != live_inv.get('id')
            or event_inv.get('status') != live_inv.get('status')
            or event_inv.get('amount_paid') != live_inv.get('amount_paid')
            or event_inv.get('total') != live_inv.get('total')
        ):
            return _ignore_snapshot('canceled_mismatch', subscription_id)
        return None

    # Same invoice id (or both absent) with all grace-driving subscription fields verified against live:
    # routers/payment.py already evaluated grace_end on the live invoice without needing a duplicate read.
    if event_inv == live_inv:
        return None

    # Invoice id changed between event delivery and live read: confirm live still qualifies for grace.
    try:
        now = int(time.time())
        live_kept = (
            cancel_grace_reads.grace_end(live_graced, now) if cancel_grace.latest_end(live_graced) > now else None
        )
    except Exception as e:
        return _fail_open(
            'unavailable',
            'Late subscription event cancel grace check skipped for %s: %s',
            _safe_id(subscription_id),
            type(e).__name__,
        )
    if live_kept is None or cancel_grace.latest_end(stripe_sub) > live_kept:
        return _ignore_snapshot('canceled_mismatch', subscription_id)
    return None


def resolve_stale_paid_snapshot(stripe_sub: dict) -> dict | None:
    """The live Stripe subscription (Stripe IO; call off the event loop) when the
    event's paid snapshot is stale or refused: Stripe no longer reports it
    active/trialing (#27851), Stripe definitively reports the subscription does
    not exist (``resource_missing``), the paid snapshot lacks a valid id, the
    live object belongs to a different id or customer, a canceled paid-through
    snapshot does not qualify for matching grace against Stripe's live canceled
    subscription, or Stripe reports it live but disagrees with the event on
    ``_paid_shape`` (#27886).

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
    needs_discounts_expand = (
        event_status == 'canceled'
        and not stripe_sub.get('discount')
        and any(isinstance(d, str) for d in stripe_sub.get('discounts') or ())
    )
    try:
        raw: Any = (
            stripe.Subscription.retrieve(subscription_id, expand=['discounts'])
            if needs_discounts_expand
            else stripe.Subscription.retrieve(subscription_id)
        )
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
        return _verify_canceled_grace_against_live(stripe_sub, live, subscription_id)
    if live_status not in LIVE_PAID_STATUSES:
        return live
    return live if _paid_shape(stripe_sub) != _paid_shape(live) else None
