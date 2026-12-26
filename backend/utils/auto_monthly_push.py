"""Copy and timing of the two pushes around the automatic move to monthly (utils/auto_monthly.py).

Stripe-free on purpose: the notifications job sends the pushes the webhook skipped at night and has
no Stripe secret, so this module imports no billing code (tests assert it).

Before: at least ``NOTICE_LEAD_SECONDS`` ahead of the move, what failed, the first day the move can
happen, the monthly amount and the two ways out. After: what was charged and where to cancel. The app
has no refund button, so the push says where to write for one.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import database.auto_monthly as store
from utils.notification_dispatch import NotificationIntent, NotificationKind, dispatch_notification
from utils.product_telemetry import emit_product_event
from utils.storefront_copy import format_money

logger = logging.getLogger(__name__)

NOTICE_LEAD_SECONDS = 48 * 60 * 60
NOTICE_SOURCE = 'stripe_auto_monthly_notice'
MOVED_SOURCE = 'stripe_auto_monthly_moved'
# Opens Home, where the payment row (before) or the confirmation row (after) is.
PUSH_DATA = {'type': 'payment_issue', 'navigate_to': '/conversations'}
SUPPORT_EMAIL = 'help@omi.me'

NOTICE_TITLE = 'Your yearly payment did not go through'
MOVED_TITLE = 'You are now on the monthly plan'


def move_day(not_before: int, time_zone: Any) -> Optional[str]:
    """The first local day the move can happen, as ``Dec 20``; None without a usable zone."""
    if not isinstance(time_zone, str) or not time_zone:
        return None
    try:
        zone = ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None
    local = datetime.fromtimestamp(int(not_before), tz=timezone.utc).astimezone(zone)
    return f'{local.strftime("%b")} {local.day}'


def notice_body(record: Mapping[str, str], not_before: int, time_zone: Any) -> Optional[str]:
    """The advance notice, or None when an amount or the day cannot be stated.

    It names Home's Update (Stripe's page, where the card is changed and the plan cancelled) and not
    Plan & Usage: a plan whose charge was declined is stored as Basic and has no Cancel there. The
    address is for a build that sells through Google Play, whose row has no Update.
    """
    day = move_day(not_before, time_zone)
    try:
        yearly = format_money(int(record['yearly_amount']), record['currency'])
        monthly = format_money(int(record['monthly_amount']), record['currency'])
        plan = record['plan']
    except (KeyError, ValueError):
        return None
    if day is None or not plan:
        return None
    return (
        f'Your yearly payment of {yearly} did not go through. On or after {day} we will move you to the '
        f'monthly plan at {monthly} a month so you keep {plan}. To update your card and stay yearly, or to '
        f'cancel, open Omi and tap Update, or write to {SUPPORT_EMAIL}.'
    )


def moved_body(record: Mapping[str, str], charged_on: Optional[str] = None) -> Optional[str]:
    """The confirmation. ``charged_on`` names the day (``Dec 20``) when the push goes out on a later day."""
    try:
        monthly = format_money(int(record['monthly_amount']), record['currency'])
    except (KeyError, ValueError):
        return None
    when = f'on {charged_on}' if charged_on else 'today'
    return (
        f'{monthly} was charged {when} and it renews monthly. Cancel in Settings > Plan & Usage. '
        f'For a refund, write to {SUPPORT_EMAIL}.'
    )


NOTICE_SENT_EVENT = 'Subscription Auto Monthly Notice Sent'
MOVE_PAID_EVENT = 'Subscription Auto Monthly Paid'
MOVE_DECLINED_EVENT = 'Subscription Auto Monthly Declined'
MOVE_SKIPPED_EVENT = 'Subscription Auto Monthly Skipped'


def emit(uid: str, event: str, **properties: Any) -> None:
    """One server event for the test's readout. Never raises; carries no id, amount or card data."""
    try:
        emit_product_event(uid=uid, event=event, properties={'experiment': 'yearly-decline-step-down', **properties})
    except Exception as error:  # noqa: BLE001 - telemetry never fails the operation
        logger.warning('auto monthly event failed event=%s error_type=%s', event, type(error).__name__)


def _dispatch(uid: str, title: str, body: str, source: str) -> int:
    outcome = dispatch_notification(
        NotificationIntent(
            user_id=uid,
            title=title,
            body=body,
            source=source,
            kind=NotificationKind.PAYMENT_RECOVERY,
            data=dict(PUSH_DATA),
        )
    )
    return int(outcome.delivered or 0)


def deliver_notice(
    uid: str,
    invoice_id: str,
    record: Mapping[str, str],
    time_zone: Any,
    now: int,
    *,
    deferred: bool = False,
    dispatch: Callable[[str, str, str, str], int] = _dispatch,
) -> str:
    """Send the advance notice and, only when a device accepted it, start the 48 hours.

    ``not_before`` is counted from this send, so a notice held until 10:00 still gives full notice.
    Without an accepted push nothing is recorded and the automatic move never runs for this invoice.
    """
    not_before = int(now) + NOTICE_LEAD_SECONDS
    body = notice_body(record, not_before, time_zone)
    if body is None:
        store.note(uid, invoice_id, notice_failed='unreadable')
        logger.info('auto monthly notice unreadable uid=%s invoice=%s', uid, invoice_id)
        emit(uid, MOVE_SKIPPED_EVENT, reason='no_notice')
        return 'notice_unreadable'
    devices = dispatch(uid, NOTICE_TITLE, body, NOTICE_SOURCE)
    if devices < 1:
        store.note(uid, invoice_id, notice_failed='no_device')
        logger.info('auto monthly notice not accepted uid=%s invoice=%s', uid, invoice_id)
        emit(uid, MOVE_SKIPPED_EVENT, reason='no_notice')
        return 'notice_no_device'
    store.accept_notice(uid, invoice_id, int(now), devices, not_before)
    logger.info('auto monthly notice sent uid=%s invoice=%s deferred=%s', uid, invoice_id, deferred)
    emit(uid, NOTICE_SENT_EVENT, deferred=deferred)
    return 'notice_sent'


def deliver_moved(
    uid: str,
    record: Mapping[str, str],
    *,
    charged_on: Optional[str] = None,
    dispatch: Callable[[str, str, str, str], int] = _dispatch,
) -> str:
    """Tell the account what was charged. The app also confirms it once from the subscription payload."""
    body = moved_body(record, charged_on)
    if body is None:
        return 'moved_unreadable'
    return 'moved_sent' if dispatch(uid, MOVED_TITLE, body, MOVED_SOURCE) >= 1 else 'moved_no_device'
