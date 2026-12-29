"""Pure pieces of the declined-trial-charge push, shared by the Stripe webhook and the notifications job.

Owns the push copy, source and tap target, the quiet-hours rule and the local-hour read. It must
import nothing heavier than the standard library: the notifications job imports it and has no
Stripe secret, so it must not load the Stripe SDK or the billing modules (tests assert this).
"""

from datetime import datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TRIAL_DECLINE_NOTIFICATION_TITLE = 'Your card was declined'
TRIAL_DECLINE_NOTIFICATION_BODY = 'Your Omi plan did not start. Update your card to turn it on.'
PAYMENT_RECOVERY_NOTIFICATION_SOURCE = 'stripe_subscription_recovery'
PAYMENT_RECOVERY_NOTIFICATION_DATA = {'type': 'payment_issue', 'navigate_to': '/conversations'}
# The trial-decline push is never sent from 22:00 to 08:00 in the owner's stored time zone.
QUIET_HOURS_START, QUIET_HOURS_END = 22, 8


def local_hour(time_zone: Any, now: Optional[datetime] = None) -> Optional[int]:
    """The hour in the stored IANA zone, or None when the zone is missing or unknown."""
    if not isinstance(time_zone, str) or not time_zone:
        return None
    try:
        zone = ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None
    return (now or datetime.now(timezone.utc)).astimezone(zone).hour


def in_quiet_hours(hour: Optional[int]) -> bool:
    """22:00 to 08:00 local. An unknown zone counts as quiet: a night push is worse than none."""
    return hour is None or hour >= QUIET_HOURS_START or hour < QUIET_HOURS_END
