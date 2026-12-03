"""Whether Home may warn a free owner that most of the month's minutes are used, and with which numbers.

Owns the optional ``free_minutes_warning`` object of ``GET /v1/users/me/subscription``. The client
shows its row only from this object, so every reason not to sell lives here, in one place:

- the numbers are the transcription seconds admission counts, and only when the allowance the
  response publishes agrees with them (the funded legacy response can carry a larger speech figure);
- usage and ``period_end`` come from one usage read that stayed inside one UTC month;
- the account has no billing relationship of any kind, open, pending or past (Stripe or Google Play).

Anything unknown omits the object. It is a display hint: it never raises into the endpoint.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, TypeVar

from database import play_subscriptions as play_subscriptions_db
from models.users import FreeMinutesWarning, PlanType, UserSubscriptionResponse

logger = logging.getLogger(__name__)

T = TypeVar('T')

MOBILE_PLATFORMS = ('ios', 'android')
PLAN_REASON = 'plan_within_allowance'
# Nothing to warn about below half of the allowance, so no billing-history read is spent there.
FIRST_THRESHOLD_PERCENT = 50


@dataclass(frozen=True)
class UsagePeriod:
    """The UTC month one usage read belongs to. ``end`` is the first second of the next month."""

    end: int
    as_of: int


def _now() -> datetime:
    return datetime.now(timezone.utc)


def read_in_one_month(read: Callable[[], T]) -> tuple[T, Optional[UsagePeriod]]:
    """Run a usage read and name its month, or ``None`` when the read crossed a UTC month boundary.

    The readers pick the month from their own clock. Sampling the clock on both sides proves which
    month that was; a read that straddles midnight cannot be dated and gets no period.
    """
    before = _now()
    value = read()
    after = _now()
    if after < before or (before.year, before.month) != (after.year, after.month):
        return value, None
    year, month = (after.year + 1, 1) if after.month == 12 else (after.year, after.month + 1)
    end = int(datetime(year, month, 1, tzinfo=timezone.utc).timestamp())
    return value, UsagePeriod(end=end, as_of=int(after.timestamp()))


def _transcription_seconds(usage: Any) -> Optional[int]:
    if not isinstance(usage, dict):
        return None
    value = usage.get('transcription_seconds', 0)
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _no_play_history(uid: str) -> bool:
    """No Google Play purchase was ever bound, granted or left pending for this account."""
    return not play_subscriptions_db.has_play_history(play_subscriptions_db.get_user_fields(uid))


def attach(
    response: UserSubscriptionResponse, uid: str, read: Mapping[str, Any], allowance: Any, platform: Any
) -> None:
    """Set ``response.free_minutes_warning`` from what the handler ``read`` while building ``response``.

    Called last: it looks at the finished response (billing, held audio) and the published allowance.
    """
    response.free_minutes_warning = resolve(
        uid,
        response,
        subscription=read.get('subscription'),
        usage=read.get('usage'),
        period=read.get('usage_period'),
        allowance=allowance,
        platform=platform,
    )


def resolve(
    uid: str,
    response: UserSubscriptionResponse,
    *,
    subscription: Any,
    usage: Any,
    period: Optional[UsagePeriod],
    allowance: Any,
    platform: Optional[str],
    no_play_history: Optional[Callable[[str], bool]] = None,
) -> Optional[FreeMinutesWarning]:
    """The warning for this response, or ``None``.

    ``subscription`` is the valid subscription the allowance was resolved for (``None`` when there
    is none), ``usage`` and ``period`` the bracketed usage read, ``allowance`` the answer the
    response publishes as ``transcription_allowance``.
    """
    try:
        if period is None or platform not in MOBILE_PLATFORMS:
            return None
        # A free plan nobody ever paid for, shown the subscription UI, with nothing to settle.
        if subscription is None or subscription.plan != PlanType.basic or getattr(subscription, 'prepaid', None):
            return None
        if not response.trial_eligible or not response.show_subscription_ui or response.payment_issue is not None:
            return None
        if response.held_audio is not None and (response.held_audio.count > 0 or response.held_audio.seconds > 0):
            return None
        backlog = response.processing_backlog
        if backlog is not None and (backlog.held_audio_count > 0 or backlog.held_audio_seconds > 0):
            return None
        # The plan's own finite allowance, with minutes left.
        limit, remaining = allowance.limit_seconds, allowance.remaining_seconds
        if not allowance.managed or allowance.reason != PLAN_REASON:
            return None
        if not isinstance(limit, int) or not isinstance(remaining, int) or limit <= 0 or not 0 < remaining <= limit:
            return None
        # Admission counts transcription seconds. A response that publishes another figure (the
        # funded legacy speech budget) has no single number to show.
        used = _transcription_seconds(usage)
        if used is None or limit - used != remaining:
            return None
        if used * 100 < limit * FIRST_THRESHOLD_PERCENT:
            return None
        # Last, and only for a reader the row would reach: one read of the Play history fields. A
        # pending purchase or one bound on hold has history without the customer flag.
        if not (no_play_history or _no_play_history)(uid):
            return None
        return FreeMinutesWarning(used_seconds=used, limit_seconds=limit, period_end=period.end, as_of=period.as_of)
    except Exception as exc:  # noqa: BLE001 - a display hint is never worth a 500; unknown means no row
        logger.warning('event=free_minutes_warning outcome=omitted exception_type=%s', type(exc).__name__)
        return None
