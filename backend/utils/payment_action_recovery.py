"""Bank confirmation for Stripe renewals. Only the invoice id crosses the webhook boundary.

The notifications job has no Stripe key. The API service revisits quiet-hour invoices
itself, checking Stripe, current ownership and deletion again before taking the same
invoice claim as the ordinary decline push. No hosted invoice link leaves this module.
"""

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import stripe
from fastapi import HTTPException
from prometheus_client import Counter

from database import redis_db, users
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils import billing_reads, billing_recovery, payment_recovery_push as push
from utils.billing_flags import payment_recovery_notification_enabled, trial_decline_push_mode
from utils.executors import db_executor, run_blocking, stripe_executor
from utils.notification_dispatch import NotificationIntent, NotificationKind, dispatch_notification
from utils.observability.reasons import ReasonFamily, reason_label

logger = logging.getLogger(__name__)
DeletionGuard = Callable[[str, str | None], Awaitable[bool]]
_PENDING = 'stripe_payment_action:pending'
_OUTCOMES = Counter(
    'omi_billing_payment_action_recovery_total',
    'Stripe verification push decisions and transport results.',
    ['outcome'],
)


class PaymentActionRecoveryOutcome(StrEnum):
    UNKNOWN = 'unknown'
    ACCEPTED = 'accepted'
    UNDELIVERED = 'undelivered'
    DEFERRED = 'deferred'
    DUPLICATE = 'duplicate'
    NOT_OWNER = 'not_owner'
    UNKNOWN_ZONE = 'unknown_zone'
    DELETING = 'deleting'
    INELIGIBLE = 'ineligible'
    TRIAL_SILENT = 'trial_silent'
    UNAVAILABLE = 'unavailable'
    DISABLED = 'disabled'
    ERROR = 'error'
    RETRY_ERROR = 'retry_error'
    QUEUE_ERROR = 'queue_error'


def enabled() -> bool:
    return payment_recovery_notification_enabled() and os.getenv(
        'STRIPE_PAYMENT_ACTION_RECOVERY_ENABLED', 'true'
    ).strip().lower() not in {
        '0',
        'false',
        'off',
        'no',
    }


def _record(outcome: str) -> None:
    _OUTCOMES.labels(
        outcome=reason_label(ReasonFamily.PAYMENT_ACTION_RECOVERY, outcome, PaymentActionRecoveryOutcome)
    ).inc()
    logger.info('stripe_payment_action_recovery outcome=%s', outcome)


def _read_invoice(invoice_id: str, expand: bool) -> dict[str, Any]:
    client = billing_reads.recovery_stripe_client()
    if expand:
        return client.invoices.retrieve(invoice_id, params={'expand': ['payment_intent']}).to_dict()
    return client.invoices.retrieve(invoice_id).to_dict()


async def notification_invoice(latest: Any) -> tuple[str, Mapping[str, Any]]:
    """Read the subscription transition's invoice, expanding the intent before choosing decline copy."""
    invoice = latest if isinstance(latest, Mapping) else {}
    invoice_id = latest if isinstance(latest, str) else invoice.get('id')
    if not isinstance(invoice_id, str) or not invoice_id.strip():
        raise ValueError('Payment recovery notification requires a current invoice id')
    if isinstance(latest, str) or (enabled() and isinstance(invoice.get('payment_intent'), str)):
        invoice = await run_blocking(stripe_executor, _read_invoice, invoice_id, enabled())
    returned_id = invoice.get('id')
    if returned_id and returned_id != invoice_id:
        raise ValueError('Payment recovery notification invoice mismatch')
    return invoice_id, invoice


def requires_action(invoice: Mapping[str, Any]) -> bool:
    intent = invoice.get('payment_intent')
    return isinstance(intent, Mapping) and (
        intent.get('status') == 'requires_action' or bool(intent.get('next_action'))
    )


def _hosted_invoice(url: object) -> bool:
    if not isinstance(url, str) or any(c.isspace() for c in url):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme == 'https' and parsed.netloc == 'invoice.stripe.com' and bool(parsed.path.strip('/'))


def _retrieve(invoice_id: str, explicit: bool) -> tuple[str, str, str] | str:
    invoice = _read_invoice(invoice_id, expand=True)
    if (
        invoice.get('id') != invoice_id
        or invoice.get('status') != 'open'
        or (invoice.get('amount_due') or 0) <= 0
        or (invoice.get('amount_remaining', invoice['amount_due']) or 0) <= 0
        or not (explicit or requires_action(invoice))
    ):
        return 'ineligible'
    details = (invoice.get('parent') or {}).get('subscription_details') or {}
    sub_id = invoice.get('subscription') or details.get('subscription')
    if not isinstance(sub_id, str) or not sub_id:
        return 'ineligible'
    sub = billing_reads.recovery_stripe_client().subscriptions.retrieve(sub_id).to_dict()
    metadata = sub.get('metadata') or {}
    uid = metadata.get('uid')
    customer = sub.get('customer')
    if (
        sub.get('id') != sub_id
        or sub.get('latest_invoice') != invoice_id
        or not isinstance(customer, str)
        or not customer
        or customer != invoice.get('customer')
        or metadata.get('app_id')
        or sub.get('status') not in ('active', 'past_due', 'unpaid')
        or sub.get('cancel_at_period_end') is not False
        or sub.get('cancel_at')
        or not billing_recovery.renewal_invoice(sub, invoice)
        or sub.get('collection_method') != 'charge_automatically'
    ):
        return 'ineligible'
    if billing_recovery.trial_charge_period(sub) and trial_decline_push_mode() != 'on':
        return 'trial_silent'
    if not isinstance(uid, str) or not uid.strip() or not _hosted_invoice(invoice.get('hosted_invoice_url')):
        return 'unavailable'
    return uid, sub_id, customer


def _defer(invoice_id: str, zone: str) -> None:
    now = datetime.now(ZoneInfo(zone))
    morning = now.replace(hour=10, minute=0, second=0, microsecond=0)
    if morning <= now:
        morning += timedelta(days=1)
    pipe = redis_db.r.pipeline()
    pipe.zadd(_PENDING, {invoice_id: int(morning.timestamp())})
    pipe.expire(_PENDING, 48 * 3600)
    pipe.execute()


def _notify(uid: str, sub_id: str, customer: str, invoice_id: str) -> str:
    stored, fields = users.get_existing_user_subscription_and_fields(uid, ('stripe_customer_id', 'time_zone'))
    if (
        not stored
        or stored.stripe_subscription_id != sub_id
        or stored.provider is not None
        or stored.prepaid
        or fields.get('stripe_customer_id') != customer
    ):
        return 'not_owner'
    zone = fields.get('time_zone')
    hour = push.local_hour(zone)
    if push.in_quiet_hours(hour):
        if hour is None or not isinstance(zone, str):
            return 'unknown_zone'
        _defer(invoice_id, zone)
        return 'deferred'
    if not redis_db.claim_payment_recovery_notification(uid, invoice_id):
        return 'duplicate'
    result = dispatch_notification(
        NotificationIntent(
            user_id=uid,
            title='Verify your payment',
            body='Your bank needs confirmation. Open Settings → Plan & Usage to verify your payment.',
            source=push.PAYMENT_RECOVERY_NOTIFICATION_SOURCE,
            kind=NotificationKind.PAYMENT_RECOVERY,
            data=dict(push.PAYMENT_RECOVERY_NOTIFICATION_DATA),
        )
    )
    return 'accepted' if result.delivered else 'undelivered'


async def _recover(invoice_id: object, explicit: bool, deletion_guard: DeletionGuard | None = None) -> str:
    if not enabled():
        return 'disabled'
    if not isinstance(invoice_id, str) or not invoice_id.startswith('in_'):
        return 'ineligible'
    try:
        owner = await run_blocking(stripe_executor, _retrieve, invoice_id, explicit)
    except stripe.InvalidRequestError as error:
        if error.code == 'resource_missing':
            return 'ineligible'
        raise
    if isinstance(owner, str):
        return owner
    uid, sub_id, customer = owner
    # A notification has no authority to cancel a subscription. Check the fence only.
    if deletion_guard is not None:
        blocked = await deletion_guard(uid, None)
    else:
        blocked = await run_blocking(db_executor, account_deletion_blocks_user_work, uid)
    if blocked:
        return 'deleting'
    return await run_blocking(db_executor, _notify, uid, sub_id, customer, invoice_id)


async def handle(invoice_id: object, explicit: bool, deletion_guard: DeletionGuard) -> str:
    try:
        outcome = await _recover(invoice_id, explicit, deletion_guard)
    except Exception:
        _record('error')
        raise HTTPException(503, 'Payment verification notification must be retried') from None
    _record(outcome)
    return outcome


async def replaces_decline(invoice_id: str, invoice: Mapping[str, Any], trial: bool, guard: DeletionGuard) -> bool:
    # The original scheduler has already confirmed the billing owner, invoice and
    # transition. Preserve its own policy if the verification push lacks metadata.
    # Never fall through on a stale invoice, ownership mismatch or deletion fence.
    if not enabled() or not requires_action(invoice) or (trial and trial_decline_push_mode() != 'on'):
        return False
    outcome = await handle(invoice_id, False, guard)
    return outcome not in ('disabled', 'unavailable', 'unknown_zone')


def _due() -> list[str]:
    # One API instance per pass. A crashed pass leaves its markers for the next instance.
    if not redis_db.r.set(_PENDING + ':lease', '1', nx=True, ex=240):
        return []
    now = int(time.time())
    redis_db.r.zremrangebyscore(_PENDING, '-inf', now - 24 * 3600)
    due = redis_db.r.zrangebyscore(_PENDING, '-inf', now, start=0, num=20)
    return [item.decode() if isinstance(item, bytes) else item for item in due]


async def drain() -> None:
    if not enabled():
        return
    for invoice_id in await run_blocking(db_executor, _due):
        try:
            # The original event is stale by morning. Require a live challenge.
            try:
                outcome = await _recover(invoice_id, explicit=False)
            except stripe.InvalidRequestError:
                # Replaying the same invalid request cannot recover this invoice.
                outcome = 'ineligible'
            _record(outcome)
            if outcome not in ('disabled', 'deferred'):
                await run_blocking(db_executor, redis_db.r.zrem, _PENDING, invoice_id)
        except Exception:
            _record('retry_error')


async def drain_forever() -> None:
    while True:
        await asyncio.sleep(300)
        try:
            await drain()
        except Exception:
            _record('queue_error')
