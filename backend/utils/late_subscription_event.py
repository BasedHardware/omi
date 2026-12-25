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
from utils import cancel_grace_reads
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


def _dict_or_empty(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _canceled_grace_inputs(stripe_sub: dict) -> tuple:
    """Every subscription field read by ``cancel_grace``, ``refunded_period``, and ``prepaid_year``."""
    meta = _dict_or_empty(stripe_sub.get('metadata'))
    return (
        stripe_sub.get('current_period_start'),
        stripe_sub.get('current_period_end'),
        stripe_sub.get('trial_end'),
        stripe_sub.get('start_date'),
        stripe_sub.get('ended_at'),
        stripe_sub.get('canceled_at'),
        tuple(meta.get(key) for key in _GRACE_METADATA_KEYS),
        stripe_sub.get('discount'),
        stripe_sub.get('discounts'),
        stripe_sub.get('lines'),
        stripe_sub.get('latest_invoice'),
    )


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

    if _paid_shape(stripe_sub)[0] != _paid_shape(live_graced)[0]:
        return _ignore_snapshot('canceled_mismatch', subscription_id)

    # Mirror payment.py's with_discounts expansion when the event carried bare discount ids.
    event_ids_only = not stripe_sub.get('discount') and any(
        isinstance(d, str) for d in stripe_sub.get('discounts') or ()
    )
    event_graced = {**stripe_sub, 'discounts': live_graced.get('discounts') or []} if event_ids_only else stripe_sub

    # Fast path: when every field cancel_grace / refunded_period / prepaid_year reads matches live
    # identically and latest_invoice is not an inline dict, payment.py already evaluated the exact
    # authoritative live grace end without needing a duplicate invoice/charge read.
    if not isinstance(event_graced.get('latest_invoice'), dict) and _canceled_grace_inputs(
        event_graced
    ) == _canceled_grace_inputs(live_graced):
        return None

    # Any field differs (or the event carried an inline latest_invoice dict): compute both grace ends
    # directly through cancel_grace_reads and refuse unless Stripe's live canceled subscription grants
    # at least as much grace as the event.
    try:
        now = int(time.time())
        live_kept = cancel_grace_reads.grace_end(live_graced, now)
        event_kept = cancel_grace_reads.grace_end(event_graced, now)
    except Exception as e:
        return _fail_open(
            'unavailable',
            'Late subscription event cancel grace check skipped for %s: %s',
            _safe_id(subscription_id),
            type(e).__name__,
        )
    if live_kept is None or event_kept is None or event_kept > live_kept:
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
    live_meta = _dict_or_empty(live.get('metadata'))
    event_meta = _dict_or_empty(stripe_sub.get('metadata'))
    live_uid, event_uid = live_meta.get('uid'), event_meta.get('uid')
    if (
        live.get('id') != subscription_id
        or (isinstance(live_customer, str) and live_customer and event_customer != live_customer)
        or (isinstance(live_uid, str) and live_uid.strip() and event_uid != live_uid)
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
