"""The one-time new-owner price for the first year of Omi Pro.

A free reader who closes the trial paywall is offered the first year of Pro at a lower price, once.
The window opens the first time the offer is shown and closes ``WINDOW_DAYS`` later; every later
touch (the Home row when the free minutes run out, the last-call push the day before it closes)
points at that same date. After the window the reader pays the catalog price.

The server owns everything the reader is told: eligibility, the window, and the prices. The
discount itself is a Stripe coupon (a one-time amount off the yearly price) that checkout applies
only while this reader's window is open (``routers.payment``). It has no promotion code, so nobody
can type it into Checkout's promotion-code field; the app asks for it with ``CHECKOUT_TOKEN``.

Off unless ``NEW_OWNER_OFFER_ENABLED`` is ``true``. The coupon and its amounts are configured,
never derived: a fixed-amount coupon is USD only, so the offer is USD only.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Optional

import database.new_owner_offers as new_owner_offers_db
import database.play_subscriptions as play_subscriptions_db
import database.users as users_db
from models.users import PlanType
from utils import local_currency

logger = logging.getLogger(__name__)

ENABLED_ENV = 'NEW_OWNER_OFFER_ENABLED'
COUPON_ENV = 'NEW_OWNER_OFFER_COUPON_ID'
# The Omi Pro yearly price the app sells (config/plan_catalog.json); REGULAR_AMOUNT is its amount.
PRICE_ID_ENV = 'STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID'

# What the app sends as ``promotion_code`` to ask checkout for this offer. Not a Stripe code.
CHECKOUT_TOKEN = 'new_owner_offer'

WINDOW_DAYS = 7
LAST_CALL_WINDOW = timedelta(hours=24)
# One sweep reads at most this many windows closing within the day, soonest first.
LAST_CALL_PAGE = 2000

# The yearly catalog price and the first-year price the code brings it to, in cents.
REGULAR_AMOUNT = 26991
OFFER_AMOUNT = 19900
CURRENCY = 'usd'

STATE_UNAVAILABLE = 'unavailable'
STATE_AVAILABLE = 'available'
STATE_OPEN = 'open'
STATE_EXPIRED = 'expired'


@dataclass(frozen=True)
class NewOwnerOffer:
    state: str
    started_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    reason: Optional[str] = None

    @property
    def shows_prices(self) -> bool:
        return self.state in (STATE_AVAILABLE, STATE_OPEN)


@dataclass(frozen=True)
class Reader:
    """What eligibility needs to know about the reader, read once per request."""

    plan_is_free: bool
    stripe_customer: bool
    play_history: bool
    trial_eligible: bool


def enabled() -> bool:
    return os.getenv(ENABLED_ENV, 'false').strip().lower() == 'true'


def coupon_id() -> Optional[str]:
    value = os.getenv(COUPON_ENV, '').strip()
    return value or None


def price_id() -> Optional[str]:
    value = os.getenv(PRICE_ID_ENV, '').strip()
    return value or None


def is_offer_code(code: Optional[str]) -> bool:
    return bool(code) and code.strip().lower() == CHECKOUT_TOKEN


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def _ineligible(reason: str) -> NewOwnerOffer:
    return NewOwnerOffer(state=STATE_UNAVAILABLE, reason=reason)


def _eligible_reader(reader: Reader, *, switch_on: bool = False) -> Optional[str]:
    """None when the reader may get the offer, else the reason they may not. ``switch_on`` stands in for
    ``NEW_OWNER_OFFER_ENABLED`` for a caller that decided this one reader itself (``utils.paywall_decline_offer``)."""
    if not (switch_on or enabled()) or not coupon_id() or not price_id():
        return 'off'
    if not reader.plan_is_free:
        return 'paid'
    # A new owner: never billed by Stripe or Google Play, and still able to start the free trial.
    if reader.stripe_customer or reader.play_history:
        return 'billing_history'
    if not reader.trial_eligible:
        return 'not_new'
    return None


def evaluate(
    reader: Reader, record: Optional[dict[str, Any]], now: Optional[datetime] = None, *, switch_on: bool = False
) -> NewOwnerOffer:
    """The offer as this reader sees it now, from their stored window (``record``) if any."""
    now = now or _now()
    if record:
        started = _aware(record.get('started_at'))
        expires = _aware(record.get('expires_at'))
        if started is None or expires is None:
            return _ineligible('record_invalid')
        if record.get('redeemed_at') is not None or not reader.plan_is_free:
            return NewOwnerOffer(state=STATE_EXPIRED, started_at=started, expires_at=expires, reason='redeemed')
        if now >= expires:
            return NewOwnerOffer(state=STATE_EXPIRED, started_at=started, expires_at=expires, reason='window_closed')
        # An open window stays open for its reader even if the switch is turned off later: the date was promised.
        if not coupon_id() or not price_id():
            return _ineligible('off')
        return NewOwnerOffer(state=STATE_OPEN, started_at=started, expires_at=expires)
    reason = _eligible_reader(reader, switch_on=switch_on)
    if reason:
        return _ineligible(reason)
    return NewOwnerOffer(state=STATE_AVAILABLE)


def new_window(now: Optional[datetime] = None, source: Optional[str] = None) -> dict[str, Any]:
    now = now or _now()
    window: dict[str, Any] = {
        'started_at': now,
        'expires_at': now + timedelta(days=WINDOW_DAYS),
        'last_call_sent_at': None,
    }
    if source:
        window['source'] = source
    return window


def start(
    reader: Reader,
    read_record: Callable[[], Optional[dict[str, Any]]],
    create_record: Callable[[dict[str, Any]], Optional[dict[str, Any]]],
    now: Optional[datetime] = None,
    source: Optional[str] = None,
) -> NewOwnerOffer:
    """Open the window the first time the offer is shown. Idempotent: an existing window is returned as is.

    ``create_record`` must only create (never overwrite) and return the stored record, so two phones
    opening the offer at once agree on one date. A ``source`` opens it for this reader while the switch
    is off, and is stored on the window: only a caller that already decided this reader passes one.
    """
    now = now or _now()
    record = read_record()
    if record:
        return evaluate(reader, record, now)
    offer = evaluate(reader, None, now, switch_on=bool(source))
    if offer.state != STATE_AVAILABLE:
        return offer
    stored = create_record(new_window(now, source)) or read_record()
    return evaluate(reader, stored, now)


def is_open(reader: Reader, record: Optional[dict[str, Any]], now: Optional[datetime] = None) -> bool:
    return evaluate(reader, record, now).state == STATE_OPEN


def due_for_last_call(record: dict[str, Any], now: Optional[datetime] = None) -> bool:
    """The window closes within ``LAST_CALL_WINDOW`` and the last call has not been sent."""
    now = now or _now()
    expires = _aware(record.get('expires_at'))
    if expires is None or record.get('last_call_sent_at') is not None or record.get('redeemed_at') is not None:
        return False
    return now < expires <= now + LAST_CALL_WINDOW


def _usd(amount: int) -> str:
    return f'${amount // 100}' if amount % 100 == 0 else f'${amount / 100:.2f}'


def last_call_message() -> tuple[str, str]:
    """Title and body of the last-call push. English only, like the other server-sent pushes."""
    return (
        'Last day for your new-owner price',
        f'Your first year of Omi Pro is {_usd(OFFER_AMOUNT)} instead of {_usd(REGULAR_AMOUNT)} until tomorrow. '
        'After that, Pro is full price.',
    )


def select_last_calls(records: Iterable[tuple[str, dict[str, Any]]], now: Optional[datetime] = None) -> list[str]:
    now = now or _now()
    return [uid for uid, record in records if due_for_last_call(record, now)]


def send_last_calls(
    records: Iterable[tuple[str, dict[str, Any]]],
    reader_for: Callable[[str], Reader],
    mark_sent: Callable[[str], None],
    mark_redeemed: Callable[[str], None],
    send: Callable[[str, str, str], object],
    skip: Callable[[str], bool],
    now: Optional[datetime] = None,
) -> tuple[int, int]:
    """One last-call push per due reader; returns (sent, failed). The storage, the push and who a mass send leaves
    out (``utils.mass_sends``) are passed in."""
    title, body = last_call_message()
    sent = failed = 0
    for uid in select_last_calls(records, now):
        if skip(uid):
            continue
        try:
            # Bought in the window: the price is used, so no reminder about it.
            if not reader_for(uid).plan_is_free:
                mark_redeemed(uid)
                continue
            # Marked first: a redelivered tick must not send the same push twice.
            mark_sent(uid)
            send(uid, title, body)
            sent += 1
        except Exception as error:  # noqa: BLE001 - one reader's failure must not stop the sweep
            failed += 1
            logger.warning(f'new-owner last call failed: {type(error).__name__}')
    return sent, failed


# ---- Storage and lookups ---------------------------------------------------------------------


def read_record(uid: str) -> Optional[dict[str, Any]]:
    return new_owner_offers_db.read_record(uid)


def create_record(uid: str, record: dict[str, Any]) -> Optional[dict[str, Any]]:
    return new_owner_offers_db.create_record(uid, record)


def mark_last_call_sent(uid: str, now: Optional[datetime] = None) -> None:
    new_owner_offers_db.mark_last_call_sent(uid, now or _now())


def mark_redeemed(uid: str, now: Optional[datetime] = None) -> None:
    new_owner_offers_db.mark_redeemed(uid, now or _now())


def due_records(now: Optional[datetime] = None) -> list[tuple[str, dict[str, Any]]]:
    """Windows closing within the last-call window, soonest first. One range on ``expires_at`` (no
    composite index); ``send_last_calls`` skips windows that already had their push."""
    now = now or _now()
    records = new_owner_offers_db.closing_between(now, now + LAST_CALL_WINDOW, LAST_CALL_PAGE)
    if len(records) >= LAST_CALL_PAGE:
        logger.warning('new-owner last-call page full; later windows wait for the next tick')
    return records


def checkout_currency(uid: str, platform: Optional[str], region: Optional[str]) -> str:
    """The currency a new Checkout would charge this reader, by the rule ``routers.payment`` uses: an
    existing Stripe customer's currency wins, else the region's approved price. ``unknown`` when the
    lookup fails, which is never a USD buyer."""
    price = price_id()
    if not price:
        return CURRENCY
    try:
        offer = local_currency.new_buyer_offer(
            platform,
            region,
            lambda: users_db.get_stripe_customer_id(uid),
            [price],
            retrieve=lambda key: local_currency.retrieve_with_options(key).to_dict_recursive(),
        )
    except Exception as error:  # noqa: BLE001 - an unknown currency is not a USD buyer
        logger.warning(f'new-owner offer currency unknown: {type(error).__name__}')
        return 'unknown'
    return (offer.currency or CURRENCY).lower()


def reader_for(uid: str) -> Reader:
    """Read the reader's plan and billing history the way the subscription endpoint decides
    ``trial_eligible`` (``routers.users._never_subscribed``). Fails closed: a lookup that fails
    reads as billing history, so nobody is promised a price checkout would refuse."""
    subscription = users_db.get_user_valid_subscription(uid)
    plan_is_free = subscription is None or subscription.plan == PlanType.basic
    try:
        stripe_customer = bool(users_db.get_stripe_customer_id(uid))
        play_history = play_subscriptions_db.is_play_customer(uid) or play_subscriptions_db.has_play_history(
            play_subscriptions_db.get_user_fields(uid)
        )
    except Exception:  # noqa: BLE001 - eligibility is a promotion, never worth a 500
        stripe_customer, play_history = True, True
    return Reader(
        plan_is_free=plan_is_free,
        stripe_customer=stripe_customer,
        play_history=play_history,
        trial_eligible=plan_is_free and not stripe_customer and not play_history,
    )
