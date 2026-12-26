"""Report Superwall-sold Stripe subscriptions to Superwall's custom store.

Superwall renders the paywall for accounts one Omi flag rule enrolls; the checkout is still ours.
A subscription sold from such a paywall carries ``superwall: "1"`` in its Stripe metadata (written
at Checkout creation, see ``checkout_metadata``), and this module turns the verified Stripe events of such a subscription into custom
store events so Superwall's experiments see revenue.

Reporting follows the marker, never the live flag, so pausing the flag leaves no hole in the
revenue of subscriptions Superwall already sold. It is strictly an observer of billing: it runs
after the webhook's own handling, reads nothing the entitlement depends on, and every failure
ends in telemetry, never in the webhook result. A missed event is repaired by replaying Stripe's
events (``scripts/superwall_revenue_backfill.py``); ``event_id`` makes that idempotent.

The first report of a subscription can wait. Superwall credits a paywall only when the
``initial_purchase`` carries the SDK's ``custom_transaction_id``, and on iOS the app learns that
id seconds after Stripe has already told us about the subscription. So when a wait is configured
the ``initial_purchase`` is not sent from the webhook: one named Cloud Task per subscription sends
it ``hold_seconds()`` later, reading the subscription again at that moment. The app hands the id
over through ``attach_custom_transaction``, which writes it to the subscription's Stripe metadata
and runs that task at once. The task is the only sender of a held report, so a report is never
sent twice with two bodies, and it lives in Cloud Tasks, so a restart cannot lose it. Without the
queue binding nothing waits and the report goes out at once, without the id.

Contract: https://superwall.com/docs/integrations/custom-stores/events
"""

# LIFECYCLE: permanent

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal

import httpx
import stripe
from fastapi import Request
from google.api_core import exceptions as gcp_errors
from prometheus_client import Counter

from config.plan_catalog import PRIMARY_BILLING_ENV_VARS, RECOGNIZED_STRIPE_PRICE_INTERVALS, resolve_stripe_price_plan
from models.users import PlanType
from utils import cloud_tasks, omi_flags
from utils.executors import postprocess_executor, run_blocking
from utils.http_client import get_webhook_circuit_breaker, get_webhook_client, get_webhook_semaphore
from utils.observability.fallback import record_fallback
from utils.observability.reasons import ReasonFamily, SuperwallRevenueOutcome, reason_label

logger = logging.getLogger(__name__)

OMI_SUPERWALL_REVENUE_EVENTS = Counter(
    'omi_superwall_revenue_events_total',
    'Custom store events for Superwall-sold Stripe subscriptions: sent (accepted, rejected), '
    'first reports left to their Cloud Task (held) or sent at once because it could not be '
    'scheduled (hold_unavailable), not sent (send_failed, stripe_read_failed, report_error) and '
    'why a marked event built none',
    ['outcome'],
)
for _outcome in SuperwallRevenueOutcome:
    OMI_SUPERWALL_REVENUE_EVENTS.labels(
        outcome=reason_label(ReasonFamily.SUPERWALL_REVENUE, _outcome, SuperwallRevenueOutcome)
    )

API_KEY_ENV = 'SUPERWALL_CUSTOM_STORE_API_KEY'
STORE_ID_ENV = 'SUPERWALL_CUSTOM_STORE_ID'
ENABLED_ENV = 'SUPERWALL_REVENUE_EVENTS_ENABLED'
# The "Omi Stripe" custom store of Superwall project 43156. Not a secret.
DEFAULT_STORE_ID = '62017'
API_BASE = 'https://api.superwall.com'

MARKER_KEY = 'superwall'
MARKER_VALUE = '1'
CUSTOM_TRANSACTION_ID_KEY = 'superwall_custom_transaction_id'

# The two products of the custom store; both are Omi Pro.
PRODUCT_BY_INTERVAL = {'month': 'omi_pro_monthly', 'year': 'omi_pro_yearly'}

SUBSCRIPTION_EVENTS = frozenset({'customer.subscription.updated', 'customer.subscription.deleted'})
INVOICE_PAID = 'invoice.paid'
CHARGE_REFUNDED = 'charge.refunded'
REPORTED_STRIPE_EVENTS = SUBSCRIPTION_EVENTS | {INVOICE_PAID, CHARGE_REFUNDED}

# The webhook answers before this runs; these only bound how long one report holds a task.
STRIPE_READ_SECONDS = 6.0
POST_TIMEOUT = httpx.Timeout(5.0, connect=2.0)
POST_ATTEMPTS = 2
RETRY_DELAY_SECONDS = 1.0
REPORT_SECONDS = 20.0

# The wait of a first report for Superwall's transaction id (module docstring).
HOLD_QUEUE_ENV = 'SUPERWALL_FIRST_REPORT_TASKS_QUEUE'
HOLD_HANDLER_URL_ENV = 'SUPERWALL_FIRST_REPORT_HANDLER_URL'
HOLD_SECONDS_ENV = 'SUPERWALL_FIRST_REPORT_HOLD_SECONDS'
DEFAULT_HOLD_SECONDS = 300
# The app may hand the id over this long after the subscription was created; no wait is longer.
ATTACH_WINDOW_SECONDS = 15 * 60
# An id is refused this long before the wait can end, so the write never races the held report.
HOLD_MARGIN_SECONDS = 10
HOLD_ENQUEUE_SECONDS = 5.0
# Deliveries of the held report's task before it gives up; the queue may stop sooner.
HELD_REPORT_ATTEMPTS = 5

_UUID = re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')
_STRIPE_ID = re.compile(r'[A-Za-z0-9_]{1,100}')
_CHECKOUT_SESSION_ID = re.compile(r'cs_[A-Za-z0-9_]{1,200}')
# https://docs.stripe.com/currencies#zero-decimal and #three-decimal. ISK and UGX are sent as
# two-decimal amounts by Stripe, so they are deliberately absent.
_ZERO_DECIMAL = frozenset(
    {'bif', 'clp', 'djf', 'gnf', 'jpy', 'kmf', 'krw', 'mga', 'pyg', 'rwf', 'vnd', 'vuv', 'xaf', 'xof', 'xpf'}
)
_THREE_DECIMAL = frozenset({'bhd', 'jod', 'kwd', 'omr', 'tnd'})
_CANCEL_REASONS = {'cancellation_requested': 'unsubscribe', 'payment_failed': 'billing_error'}
_LIVE_STATUSES = ('active', 'trialing', 'past_due')


# ---------------------------------------------------------------------------
# Checkout: the marker
# ---------------------------------------------------------------------------


def valid_custom_transaction_id(value: Any) -> str | None:
    """Superwall's per-purchase UUID exactly as the SDK sent it, or None for anything else."""
    return value if isinstance(value, str) and _UUID.fullmatch(value) else None


def checkout_metadata(uid: str, platform: str | None, superwall_paywall: bool | None) -> dict[str, str]:
    """Stripe metadata that marks a new subscription as sold by a Superwall paywall; empty otherwise.

    Marked only when the Superwall paywall rule enrolls this account on the phone platform that
    asked (``X-App-Platform``; no or unknown platform is never enrolled) and the app did not say
    the checkout started somewhere else (``superwall_paywall`` False). True and absent are the
    same: a build from before the field exists is trusted on the rule alone, and a client can
    never mark an account the rule does not enroll. An unreadable flag store, or any error reading
    it, marks nobody: the checkout then is exactly today's.
    """
    if superwall_paywall is False:
        return {}
    try:
        if not omi_flags.shows_superwall_paywall(uid, platform):
            return {}
    except Exception as error:
        logger.warning('superwall checkout marker skipped error_type=%s', type(error).__name__)
        record_fallback(
            component='feature_flags',
            from_mode='superwall_checkout_marker',
            to_mode='unmarked',
            reason='unavailable',
            outcome='degraded',
        )
        return {}
    return {MARKER_KEY: MARKER_VALUE}


# ---------------------------------------------------------------------------
# Stripe payload readers (2024-04-10 webhook payloads and the newer nested shapes)
# ---------------------------------------------------------------------------


def _mapping(value: Any) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _reference(value: Any) -> str | None:
    if isinstance(value, Mapping):
        value = value.get('id')
    return value if isinstance(value, str) and _STRIPE_ID.fullmatch(value) else None


def _timestamp(value: Any) -> int | None:
    return value if type(value) is int and 946684800 <= value <= 253402300799 else None


def _iso(value: int) -> str:
    return datetime.fromtimestamp(value, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _marked(metadata: Any) -> bool:
    return _mapping(metadata).get(MARKER_KEY) == MARKER_VALUE


def _subscription_details(invoice: Mapping) -> Mapping:
    return _mapping(invoice.get('subscription_details')) or _mapping(
        _mapping(invoice.get('parent')).get('subscription_details')
    )


def invoice_subscription_id(invoice: Mapping) -> str | None:
    return _reference(invoice.get('subscription')) or _reference(_subscription_details(invoice).get('subscription'))


def _first_item(subscription: Mapping) -> Mapping:
    items = _mapping(subscription.get('items')).get('data')
    return _mapping(items[0]) if isinstance(items, list) and len(items) == 1 else {}


def _period(subscription: Mapping) -> tuple[int | None, int | None]:
    item = _first_item(subscription)
    start = _timestamp(subscription.get('current_period_start')) or _timestamp(item.get('current_period_start'))
    end = _timestamp(subscription.get('current_period_end')) or _timestamp(item.get('current_period_end'))
    return start, end


def _product_for_price(price: Any, interval_hint: Any = None) -> str | None:
    """The custom store product a Stripe price sells, or None when it is not an Omi Pro price."""
    price_id = _reference(price)
    if not price_id:
        return None
    try:
        if resolve_stripe_price_plan(price_id) != PlanType.unlimited_v2:
            return None
    except ValueError:
        return None
    recurring = _mapping(_mapping(price).get('recurring'))
    interval = recurring.get('interval') or interval_hint or RECOGNIZED_STRIPE_PRICE_INTERVALS.get(price_id)
    if interval is None:
        for candidate, env_var in PRIMARY_BILLING_ENV_VARS[PlanType.unlimited_v2].items():
            if os.getenv(env_var) == price_id:
                interval = candidate
    if recurring.get('interval_count', 1) != 1:
        return None
    return PRODUCT_BY_INTERVAL.get(interval) if isinstance(interval, str) else None


def _subscription_product(subscription: Mapping) -> str | None:
    return _product_for_price(_first_item(subscription).get('price'))


def _line_price(line: Mapping) -> tuple[Any, Any]:
    """(price or price id, interval hint) of an invoice line in either payload shape."""
    price = line.get('price')
    if price:
        return price, _mapping(line.get('plan')).get('interval')
    details = _mapping(_mapping(line.get('pricing')).get('price_details'))
    return details.get('price'), None


def _main_line(invoice: Mapping) -> Mapping | None:
    """The line that carries the period this invoice pays for: the one ending last."""
    lines = _mapping(invoice.get('lines'))
    data = lines.get('data')
    if lines.get('has_more') or not isinstance(data, list):
        return None
    best: Mapping | None = None
    for line in data:
        line = _mapping(line)
        period = _mapping(line.get('period'))
        if _line_price(line)[0] is None or _timestamp(period.get('start')) is None:
            continue
        if _timestamp(period.get('end')) is None:
            continue
        key = (period['end'], line.get('amount') if type(line.get('amount')) is int else 0)
        if best is None or key > (best['period']['end'], best.get('amount') if type(best.get('amount')) is int else 0):
            best = line
    return best


def _net_amount(invoice: Mapping) -> int | None:
    """What the invoice charges after discounts and before tax, in minor units."""
    net = invoice.get('total_excluding_tax')
    if type(net) is int:
        return net
    total = invoice.get('total')
    if type(total) is not int:
        return None
    tax = invoice.get('tax')
    if type(tax) is not int:
        taxes = invoice.get('total_taxes') or invoice.get('total_tax_amounts') or []
        tax = sum(row.get('amount', 0) for row in taxes if isinstance(row, Mapping) and not row.get('inclusive'))
    return total - tax


def major_units(amount_minor: int, currency: str) -> str:
    """A Stripe minor-unit amount as Superwall's decimal string in major units."""
    code = currency.lower()
    exponent = 0 if code in _ZERO_DECIMAL else 3 if code in _THREE_DECIMAL else 2
    if amount_minor == 0:
        return '0'
    return str(Decimal(amount_minor).scaleb(-exponent)) if exponent else str(amount_minor)


def _price(amount_minor: int, currency: Any) -> dict[str, str] | None:
    if not isinstance(currency, str) or not re.fullmatch(r'[A-Za-z]{3}', currency) or amount_minor < 0:
        return None
    return {'amount': major_units(amount_minor, currency), 'currency': currency.upper()}


# ---------------------------------------------------------------------------
# The event builder (pure: no IO, no clock)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Built:
    """Custom store events for one Stripe event, or why there are none.

    ``skipped`` is a closed vocabulary (it is a metric label): ``not_reported`` (nothing for
    Superwall in this event), ``unmarked``, ``missing_uid``, ``unknown_plan``, ``partial_refund``,
    ``refund_not_current_period``, ``unsupported_invoice``, ``context_missing``, ``malformed``.
    """

    events: tuple[dict[str, Any], ...] = ()
    skipped: str | None = None


def _skip(reason: str) -> Built:
    return Built(skipped=reason)


def is_candidate(event: Mapping) -> bool:
    """Cheap, IO-free: could this verified Stripe event concern a marked subscription?

    A subscription event carries its metadata, an invoice carries the snapshot taken when it was
    finalized, so everybody else's events stop here. A refunded charge carries neither; a full
    refund of an invoiced charge is looked up.
    """
    kind = event.get('type')
    obj = _mapping(_mapping(event.get('data')).get('object'))
    if kind in SUBSCRIPTION_EVENTS:
        return _marked(obj.get('metadata'))
    if kind == INVOICE_PAID:
        return _marked(_subscription_details(obj).get('metadata'))
    if kind == CHARGE_REFUNDED:
        return obj.get('refunded') is True and bool(_reference(obj.get('invoice')))
    return False


def needs(event: Mapping) -> tuple[str | None, str | None]:
    """(invoice id, subscription id) the builder needs read from Stripe for this event."""
    kind = event.get('type')
    obj = _mapping(_mapping(event.get('data')).get('object'))
    if kind == INVOICE_PAID:
        return None, invoice_subscription_id(obj)
    if kind == CHARGE_REFUNDED:
        return _reference(obj.get('invoice')), None
    return None, None


def _base(event: Mapping, kind: str, uid: str, product: str, subscription_id: str) -> dict[str, Any] | None:
    created = _timestamp(event.get('created'))
    event_id = _reference(event.get('id'))
    if created is None or event_id is None or type(event.get('livemode')) is not bool:
        return None
    return {
        # One Stripe event can hold two changes (a failed payment and a cancellation), so the
        # type is part of the id. Stripe redeliveries and backfill replays produce the same id.
        'event_id': f'{event_id}:{kind}',
        'type': kind,
        'app_user_id': uid,
        'product_id': product,
        'subscription_id': subscription_id,
        'environment': 'production' if event['livemode'] else 'sandbox',
        'occurred_at': _iso(created),
    }


def _uid(metadata: Any) -> str | None:
    uid = _mapping(metadata).get('uid')
    if not isinstance(uid, str) or not uid or uid != uid.strip() or len(uid) > 128:
        return None
    return uid


def _trial_period(subscription: Mapping, period_end: int) -> bool:
    trial_end = _timestamp(subscription.get('trial_end'))
    return trial_end is not None and period_end <= trial_end


def _from_subscription_event(event: Mapping, adopted: bool) -> Built:
    subscription = _mapping(_mapping(event.get('data')).get('object'))
    previous = _mapping(_mapping(event.get('data')).get('previous_attributes'))
    if not adopted and not _marked(subscription.get('metadata')):
        return _skip('unmarked')
    uid = _uid(subscription.get('metadata'))
    if uid is None:
        return _skip('missing_uid')
    subscription_id = _reference(subscription.get('id'))
    start, end = _period(subscription)
    if subscription_id is None or start is None or end is None or end < start:
        return _skip('malformed')
    product = _subscription_product(subscription)
    if product is None:
        return _skip('unknown_plan')
    status = subscription.get('status')
    stripe_reason = _mapping(subscription.get('cancellation_details')).get('reason')
    reason = _CANCEL_REASONS.get(stripe_reason, 'unknown') if isinstance(stripe_reason, str) else 'unknown'

    kinds: list[tuple[str, dict[str, Any]]] = []
    if event.get('type') == 'customer.subscription.deleted':
        kinds.append(('expiration', {'cancel_reason': reason}))
    else:
        if status == 'past_due' and previous.get('status') in ('active', 'trialing'):
            kinds.append(('billing_issue', {}))
        if 'cancel_at_period_end' in previous or 'cancel_at' in previous:
            was = previous.get('cancel_at_period_end', subscription.get('cancel_at_period_end')) is True or (
                previous.get('cancel_at', subscription.get('cancel_at')) is not None
            )
            now = subscription.get('cancel_at_period_end') is True or subscription.get('cancel_at') is not None
            if status in _LIVE_STATUSES and now and not was:
                kinds.append(('cancellation', {'cancel_reason': reason}))
            elif status in _LIVE_STATUSES and was and not now:
                kinds.append(('uncancellation', {}))
        if 'items' in previous and 'latest_invoice' not in previous:
            # A switch that produced an invoice is reported when that invoice is paid.
            before = _product_for_price(_first_item({'items': previous.get('items')}).get('price'))
            if before != product:
                kinds.append(('product_change', {}))
        if status == 'unpaid' and previous.get('status') in _LIVE_STATUSES:
            kinds.append(('expiration', {'cancel_reason': 'billing_error'}))
    if not kinds:
        return _skip('not_reported')

    transaction_id = _reference(subscription.get('latest_invoice')) or f'{subscription_id}:{start}'
    # Stripe has advanced to the unpaid period. A simultaneous cancellation must not extend it either.
    expires_at = _iso(start if status == 'past_due' else end)
    events = []
    for kind, extra in kinds:
        base = _base(event, kind, uid, product, subscription_id)
        if base is None:
            return _skip('malformed')
        events.append(
            {
                **base,
                'transaction_id': transaction_id,
                'purchased_at': _iso(start),
                'expires_at': None if kind == 'expiration' else expires_at,
                'period_type': 'trial' if _trial_period(subscription, end) else 'normal',
                **extra,
            }
        )
    return Built(events=tuple(events))


def _invoice_context(invoice: Mapping, subscription: Mapping, adopted: bool) -> tuple[str, str, str, int, int] | str:
    """(uid, subscription id, product, period start, period end) of a marked invoice, or a skip reason."""
    snapshot = _subscription_details(invoice).get('metadata')
    if not adopted and not _marked(snapshot):
        return 'unmarked'
    uid = _uid(snapshot) or _uid(subscription.get('metadata'))
    if uid is None:
        return 'missing_uid'
    subscription_id = invoice_subscription_id(invoice)
    line = _main_line(invoice)
    if subscription_id is None or line is None or subscription_id != _reference(subscription.get('id')):
        return 'malformed'
    price, interval_hint = _line_price(line)
    item_price = _first_item(subscription).get('price')
    if _reference(price) == _reference(item_price) and isinstance(item_price, Mapping):
        price = item_price
    product = _product_for_price(price, interval_hint)
    if product is None:
        return 'unknown_plan'
    period = line['period']
    if period['end'] < period['start']:
        return 'malformed'
    return uid, subscription_id, product, period['start'], period['end']


def _from_invoice_paid(event: Mapping, subscription: Mapping | None, adopted: bool) -> Built:
    invoice = _mapping(_mapping(event.get('data')).get('object'))
    if not adopted and not _marked(_subscription_details(invoice).get('metadata')):
        return _skip('unmarked')
    if subscription is None:
        return _skip('context_missing')
    context = _invoice_context(invoice, subscription, adopted)
    if isinstance(context, str):
        return _skip(context)
    uid, subscription_id, product, start, end = context
    invoice_id = _reference(invoice.get('id'))
    net = _net_amount(invoice)
    if invoice_id is None or net is None:
        return _skip('malformed')

    billing_reason = invoice.get('billing_reason')
    trial_start = _timestamp(subscription.get('trial_start'))
    trial_end = _timestamp(subscription.get('trial_end'))
    extra: dict[str, Any] = {}
    period_type = 'normal'
    if billing_reason == 'subscription_create':
        kind = 'initial_purchase'
        if trial_start is not None and (start == trial_start or end == trial_end):
            period_type = 'trial'
        transaction = valid_custom_transaction_id(
            _mapping(_subscription_details(invoice).get('metadata')).get(CUSTOM_TRANSACTION_ID_KEY)
            or _mapping(subscription.get('metadata')).get(CUSTOM_TRANSACTION_ID_KEY)
        )
        if transaction:
            extra['custom_transaction_id'] = transaction
    elif billing_reason == 'subscription_cycle' or (billing_reason == 'subscription_update' and net > 0):
        kind = 'renewal'
        if trial_end is not None and start == trial_end:
            extra['is_trial_conversion'] = True
    elif billing_reason == 'subscription_update':
        # A switch that charged nothing: the product moved, no money did.
        kind = 'product_change'
    else:
        return _skip('unsupported_invoice')

    if kind != 'product_change':
        price = _price(net, invoice.get('currency'))
        if price is None:
            return _skip('malformed')
        extra['price'] = price
    base = _base(event, kind, uid, product, subscription_id)
    if base is None:
        return _skip('malformed')
    return Built(
        events=(
            {
                **base,
                'transaction_id': invoice_id,
                'purchased_at': _iso(start),
                'expires_at': _iso(end),
                'period_type': period_type,
                **extra,
            },
        )
    )


def _from_charge_refunded(
    event: Mapping, subscription: Mapping | None, invoice: Mapping | None, adopted: bool
) -> Built:
    charge = _mapping(_mapping(event.get('data')).get('object'))
    amount, refunded = charge.get('amount'), charge.get('amount_refunded')
    if charge.get('refunded') is not True or type(amount) is not int or refunded != amount or amount <= 0:
        # Superwall takes full refunds only.
        return _skip('partial_refund')
    if invoice is None:
        return _skip('context_missing' if _reference(charge.get('invoice')) else 'not_reported')
    if invoice_subscription_id(invoice) is None:
        return _skip('not_reported')
    if not adopted and not _marked(_subscription_details(invoice).get('metadata')):
        return _skip('unmarked')
    if subscription is None:
        return _skip('context_missing')
    context = _invoice_context(invoice, subscription, adopted)
    if isinstance(context, str):
        return _skip(context)
    uid, subscription_id, product, start, _end = context
    invoice_id = _reference(invoice.get('id'))
    if invoice_id is None or _reference(subscription.get('latest_invoice')) != invoice_id:
        # A refund ends the subscription for good in Superwall; only the current period counts.
        return _skip('refund_not_current_period')
    # Even cancel_at_period_end can be undone. Superwall never restores a refunded subscription id.
    if subscription.get('status') != 'canceled':
        return _skip('not_reported')
    net = _net_amount(invoice)
    price = _price(min(amount, net) if type(net) is int and net > 0 else amount, charge.get('currency'))
    base = _base(event, 'refund', uid, product, subscription_id)
    if base is None or price is None:
        return _skip('malformed')
    return Built(
        events=(
            {
                **base,
                'transaction_id': invoice_id,
                'purchased_at': _iso(start),
                'expires_at': None,
                'period_type': 'normal',
                'price': price,
                'cancel_reason': 'customer_support',
            },
        )
    )


def build_events(
    event: Mapping,
    *,
    subscription: Mapping | None = None,
    invoice: Mapping | None = None,
    adopted: bool = False,
) -> Built:
    """Custom store events for one verified Stripe event.

    ``subscription`` (and ``invoice`` for a refund) are the Stripe objects ``needs`` names, read
    by the caller; only fields that do not change after the fact are taken from them, so replaying
    an old event builds the same body as the live delivery did.

    ``adopted`` is for the backfill alone: the caller vouches that this subscription was sold by a
    Superwall paywall before the marker existed, so events from before the marker count too.
    """
    kind = event.get('type')
    if kind in SUBSCRIPTION_EVENTS:
        return _from_subscription_event(event, adopted)
    if kind == INVOICE_PAID:
        return _from_invoice_paid(event, subscription, adopted)
    if kind == CHARGE_REFUNDED:
        return _from_charge_refunded(event, subscription, invoice, adopted)
    return _skip('not_reported')


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def enabled() -> bool:
    """The switch: reporting is on unless set off. Without an API key it is off regardless."""
    return os.getenv(ENABLED_ENV, 'true').strip().lower() not in {'0', 'false', 'off', 'no'}


def _api_key() -> str | None:
    return (os.getenv(API_KEY_ENV) or '').strip() or None


def configured() -> bool:
    return enabled() and _api_key() is not None


def wants(event: Mapping) -> bool:
    """Whether the webhook should schedule a report for this event. IO-free and never raises."""
    try:
        return configured() and is_candidate(event)
    except Exception:
        return False


def events_url() -> str:
    store_id = (os.getenv(STORE_ID_ENV) or '').strip() or DEFAULT_STORE_ID
    return f'{API_BASE}/v2/custom-stores/{store_id}/events'


def _count(outcome: str, n: int = 1) -> None:
    try:
        OMI_SUPERWALL_REVENUE_EVENTS.labels(
            outcome=reason_label(ReasonFamily.SUPERWALL_REVENUE, outcome, SuperwallRevenueOutcome)
        ).inc(n)
    except Exception:
        pass


def _fell_open(reason: str) -> None:
    record_fallback(
        component='other',
        from_mode='superwall_revenue_event',
        to_mode='not_reported',
        reason=reason,
        outcome='degraded',
        log=logger,
    )


def read_stripe_context(event: Mapping, *, adopted: bool = False) -> tuple[dict | None, dict | None]:
    """(subscription, invoice) the builder needs for this event. Blocking Stripe reads."""
    invoice_id, subscription_id = needs(event)
    invoice = None
    if invoice_id:
        invoice = stripe.Invoice.retrieve(invoice_id).to_dict_recursive()
        # Everybody else's refund stops at this one read.
        marked = adopted or _marked(_subscription_details(invoice).get('metadata'))
        subscription_id = invoice_subscription_id(invoice) if marked else None
    subscription = stripe.Subscription.retrieve(subscription_id).to_dict_recursive() if subscription_id else None
    return subscription, invoice


class _Retryable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


async def post_events(events: list[dict[str, Any]]) -> dict[str, int]:
    """Send one batch (at most 100). Returns accepted/rejected counts; raises on a failed request."""
    api_key = _api_key()
    if api_key is None:
        raise _Retryable('unconfigured')
    url = events_url()
    breaker = get_webhook_circuit_breaker(url)
    if not breaker.allow_request():
        raise _Retryable('circuit_open')
    try:
        async with get_webhook_semaphore():
            response = await get_webhook_client().post(
                url,
                json={'events': events},
                headers={'Authorization': f'Bearer {api_key}'},
                timeout=POST_TIMEOUT,
            )
    except httpx.TimeoutException:
        breaker.record_failure()
        raise _Retryable('timeout') from None
    except httpx.HTTPError:
        breaker.record_failure()
        raise _Retryable('transport_error') from None
    if response.status_code == 429:
        raise _Retryable('http_429')
    if response.status_code >= 500:
        breaker.record_failure()
        raise _Retryable('provider_5xx')
    breaker.record_success()
    if response.status_code != 200:
        # A request Superwall refuses as a whole (bad key, unknown field): a retry cannot fix it.
        logger.error('superwall revenue request refused status=%s', response.status_code)
        raise ValueError('http_error')
    try:
        results = response.json()['results']
        rejected = [r for r in results if r.get('status') != 'accepted']
    except Exception:
        raise ValueError('malformed') from None
    for result in rejected:
        # The event itself is wrong and will not fix itself; resending cannot help.
        code = re.sub(r'[^a-z0-9_]', '_', str(_mapping(result.get('error')).get('code'))[:64].lower())
        event_id = re.sub(r'[^A-Za-z0-9_:.-]', '_', str(result.get('event_id'))[:128])
        logger.error('superwall revenue event rejected event_id=%s code=%s', event_id, code)
    return {'accepted': len(results) - len(rejected), 'rejected': len(rejected)}


class _Undelivered(Exception):
    """A report that did not reach Superwall: the metric outcome, the fallback reason, and
    whether a later attempt could succeed."""

    def __init__(self, outcome: str, reason: str, *, retryable: bool, n: int = 1):
        super().__init__(reason)
        self.outcome = outcome
        self.reason = reason
        self.retryable = retryable
        self.n = n


def _gave_up(error: _Undelivered) -> None:
    _count(error.outcome, error.n)
    _fell_open(error.reason)


async def _send(events: list[dict[str, Any]]) -> None:
    for attempt in range(POST_ATTEMPTS):
        try:
            counts = await post_events(events)
        except _Retryable as error:
            if attempt + 1 < POST_ATTEMPTS and error.reason not in ('circuit_open', 'unconfigured'):
                await asyncio.sleep(RETRY_DELAY_SECONDS)
                continue
            raise _Undelivered('send_failed', error.reason, retryable=True, n=len(events)) from None
        except ValueError as error:
            raise _Undelivered('send_failed', str(error), retryable=False, n=len(events)) from None
        _count('accepted', counts['accepted'])
        _count('rejected', counts['rejected'])
        return


async def _stripe_read(read: Any, *args: Any) -> Any:
    try:
        return await asyncio.wait_for(run_blocking(postprocess_executor, read, *args), timeout=STRIPE_READ_SECONDS)
    except Exception as error:
        logger.warning('superwall revenue stripe read failed error_type=%s', type(error).__name__)
        reason = 'timeout' if isinstance(error, asyncio.TimeoutError) else 'unavailable'
        raise _Undelivered('stripe_read_failed', reason, retryable=True) from None


async def _build(event: Mapping) -> list[dict[str, Any]]:
    """The events of one Stripe event, read fresh from Stripe; empty when there is nothing to send."""
    subscription = invoice = None
    if any(needs(event)):
        subscription, invoice = await _stripe_read(read_stripe_context, event)
    built = build_events(event, subscription=subscription, invoice=invoice)
    if built.skipped:
        _count(built.skipped)
    return list(built.events)


async def _report(event: Mapping) -> None:
    try:
        events = await _build(event)
        if events and not await _held(event, events):
            await _send(events)
    except _Undelivered as error:
        _gave_up(error)


# ---------------------------------------------------------------------------
# The first report waits for Superwall's transaction id
# ---------------------------------------------------------------------------


def _hold_binding() -> tuple[str, str] | None:
    queue = (os.getenv(HOLD_QUEUE_ENV) or '').strip()
    url = (os.getenv(HOLD_HANDLER_URL_ENV) or '').strip()
    return (queue, url) if queue and url else None


def hold_seconds() -> int:
    """How long a first report waits for the id; 0 when nothing waits (no queue binding)."""
    if _hold_binding() is None:
        return 0
    try:
        seconds = int((os.getenv(HOLD_SECONDS_ENV) or '').strip() or DEFAULT_HOLD_SECONDS)
    except ValueError:
        seconds = DEFAULT_HOLD_SECONDS
    return max(0, min(seconds, ATTACH_WINDOW_SECONDS))


def first_report_task_id(subscription_id: str) -> str:
    return f'superwall-first-{subscription_id}'


def verify_held_report_task(request: Request) -> int:
    """FastAPI dependency of the held report's task route; the task's retry count. 403 unless
    this service is the configured target and the caller is the Cloud Tasks invoker."""
    binding = _hold_binding()
    return cloud_tasks.verify_configured_cloud_tasks_oidc(
        request, audience=binding[1] if binding else '', invoker_sa=os.getenv('SYNC_TASKS_INVOKER_SA', '')
    )


def _schedule_held_report(stripe_event_id: str, subscription_id: str, seconds: int) -> None:
    binding = _hold_binding()
    if binding is None:
        raise RuntimeError('unconfigured')
    queue, url = binding
    # A duplicate name is a Stripe redelivery of an event whose report is already waiting.
    cloud_tasks.enqueue_named_task(
        queue,
        url,
        first_report_task_id(subscription_id),
        {'stripe_event_id': stripe_event_id},
        audience=url,
        schedule_at=int(time.time()) + seconds,
    )


async def _held(event: Mapping, events: list[dict[str, Any]]) -> bool:
    """Leave an ``initial_purchase`` that has no transaction id yet to its Cloud Task.

    An ambiguous create is retried under the same task name. If it remains ambiguous,
    leave delivery to the task or a later replay; the webhook must not send a competing body."""
    seconds = hold_seconds()
    first = events[0]
    if not seconds or len(events) != 1 or first.get('type') != 'initial_purchase' or 'custom_transaction_id' in first:
        return False
    for attempt in range(2):
        try:
            await asyncio.wait_for(
                run_blocking(
                    postprocess_executor, _schedule_held_report, str(event.get('id')), first['subscription_id'], seconds
                ),
                timeout=HOLD_ENQUEUE_SECONDS,
            )
            break
        except Exception as error:
            logger.warning(
                'superwall first report enqueue failed attempt=%d error_type=%s', attempt + 1, type(error).__name__
            )
            if attempt:
                # Even a definite refusal of the retry cannot rule out a late first create.
                reason = 'timeout' if isinstance(error, (TimeoutError, gcp_errors.DeadlineExceeded)) else 'unavailable'
                raise _Undelivered('report_error', reason, retryable=True) from error
            if isinstance(
                error,
                (
                    cloud_tasks.TaskBindingError,
                    gcp_errors.InvalidArgument,
                    gcp_errors.NotFound,
                    gcp_errors.FailedPrecondition,
                    gcp_errors.PermissionDenied,
                    gcp_errors.Unauthenticated,
                ),
            ):
                _count('hold_unavailable')
                record_fallback(
                    component='other',
                    from_mode='superwall_first_report_wait',
                    to_mode='sent_without_wait',
                    reason='unavailable',
                    outcome='degraded',
                    log=logger,
                )
                return False
    _count('held')
    return True


AttachStatus = Literal['attached', 'already_attached', 'conflict', 'too_late', 'no_subscription', 'off']


class HeldReportRetry(Exception):
    """The held report was not delivered and Cloud Tasks should deliver its task again."""


def _read_stripe_event(stripe_event_id: str) -> dict:
    return stripe.Event.retrieve(stripe_event_id).to_dict_recursive()


async def send_held_first_report(stripe_event_id: str, attempt: int) -> str:
    """Run by the held report's Cloud Task: build the report from Stripe as it is now and send it.

    Returns what happened. Raises ``HeldReportRetry`` while another delivery could still succeed;
    after ``HELD_REPORT_ATTEMPTS`` it gives up with the same telemetry as a webhook report."""
    if not configured():
        return 'off'
    try:
        event = await _stripe_read(_read_stripe_event, stripe_event_id)
        if not is_candidate(event):
            _count('not_reported')
            return 'not_reported'
        events = await _build(event)
        if not events:
            return 'skipped'
        await _send(events)
        return 'sent'
    except _Undelivered as error:
        if error.retryable and attempt + 1 < HELD_REPORT_ATTEMPTS:
            raise HeldReportRetry(error.reason) from None
        _gave_up(error)
        return error.outcome


def _latest_marked_subscription(
    uid: str, session_id: str | None, customer_id: str | None, subscription_id: str | None
) -> dict | None:
    """The newest Superwall-sold subscription that names ``uid`` as its owner, or None."""
    candidates: list[dict] = []
    if session_id and _CHECKOUT_SESSION_ID.fullmatch(session_id):
        try:
            session = stripe.checkout.Session.retrieve(session_id).to_dict_recursive()
        except stripe.InvalidRequestError:
            session = {}
        reference = _reference(session.get('subscription'))
        if reference and _mapping(session.get('metadata')).get('uid') == uid:
            candidates.append(stripe.Subscription.retrieve(reference).to_dict_recursive())
    if not candidates and customer_id:
        listed = stripe.Subscription.list(customer=customer_id, status='all', limit=10)
        candidates.extend(item.to_dict_recursive() for item in listed.data)
    if not candidates and subscription_id and subscription_id.startswith('sub_'):
        candidates.append(stripe.Subscription.retrieve(subscription_id).to_dict_recursive())
    owned = [c for c in candidates if _marked(c.get('metadata')) and _mapping(c.get('metadata')).get('uid') == uid]
    return max(owned, key=lambda c: _timestamp(c.get('created')) or 0, default=None)


def _release_held_report(subscription_id: str) -> None:
    binding = _hold_binding()
    if binding is None:
        return
    try:
        cloud_tasks.run_named_task_now(binding[0], first_report_task_id(subscription_id))
    except Exception as error:
        # The task still runs at its own time and reads the id then.
        logger.warning('superwall held report not released error_type=%s', type(error).__name__)


def attach_custom_transaction(
    uid: str,
    custom_transaction_id: str,
    *,
    session_id: str | None = None,
    customer_id: str | None = None,
    subscription_id: str | None = None,
) -> AttachStatus:
    """Give the caller's newest Superwall-sold subscription its ``custom_transaction_id``.

    Blocking Stripe calls. Writes only while the first report can still carry the id: the
    subscription is the caller's, has no id, and its held report has not been sent. Returns
    ``attached``, ``already_attached`` (same id again), ``conflict`` (it has another id),
    ``too_late``, ``no_subscription`` or ``off``; the id is never written in the last four."""
    if not configured():
        return 'off'
    subscription = _latest_marked_subscription(uid, session_id, customer_id, subscription_id)
    found = _reference(subscription.get('id')) if subscription else None
    if subscription is None or found is None:
        return 'no_subscription'
    existing = _mapping(subscription.get('metadata')).get(CUSTOM_TRANSACTION_ID_KEY)
    if existing:
        if str(existing).lower() != custom_transaction_id.lower():
            return 'conflict'
        _release_held_report(found)
        return 'already_attached'
    created = _timestamp(subscription.get('created'))
    age = time.time() - created if created is not None else None
    if age is None or age > ATTACH_WINDOW_SECONDS or age >= hold_seconds() - HOLD_MARGIN_SECONDS:
        return 'too_late'
    stripe.Subscription.modify(found, metadata={CUSTOM_TRANSACTION_ID_KEY: custom_transaction_id})
    _release_held_report(found)
    return 'attached'


async def report_stripe_event(event: Mapping) -> None:
    """Best effort, after the webhook's own handling. Never raises and never outlives its bound."""
    try:
        if not configured() or not is_candidate(event):
            return
        await asyncio.wait_for(_report(event), timeout=REPORT_SECONDS)
    except Exception as error:
        logger.warning('superwall revenue report failed error_type=%s', type(error).__name__)
        _count('report_error')
        _fell_open('timeout' if isinstance(error, asyncio.TimeoutError) else 'other')
