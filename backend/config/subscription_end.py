"""Fixed end dates (Stripe ``cancel_at``) on a plan that is still running. Pure module: no I/O."""

from __future__ import annotations

from calendar import monthrange
from datetime import datetime, timezone
from typing import Mapping, Optional

from config import prepaid_year


def own_period_end(subscription: Mapping) -> Optional[int]:
    """Where the period ends without a fixed end: the trial's end, or its start plus the plan's interval on the
    billing day. Stripe reports an earlier fixed end as ``current_period_end`` too. None: cannot tell."""
    if subscription.get('status') == 'trialing':
        return subscription.get('trial_end')
    started = subscription.get('current_period_start')
    items = (subscription.get('items') or {}).get('data') or []
    terms = [(item.get('price') or {}).get('recurring') or {} for item in items]
    intervals = {(term.get('interval'), term.get('interval_count') or 1) for term in terms}
    if not isinstance(started, int) or len(intervals) != 1:
        return None
    interval, count = intervals.pop()
    if interval not in ('month', 'year'):
        return None
    start = datetime.fromtimestamp(started, timezone.utc)
    anchor = datetime.fromtimestamp(subscription.get('billing_cycle_anchor') or started, timezone.utc)
    years, month = divmod(start.month - 1 + count * (12 if interval == 'year' else 1), 12)
    year, month = start.year + years, month + 1
    day = min(anchor.day, monthrange(year, month)[1])
    return int(start.replace(year=year, month=month, day=day).timestamp())


def within_paid_time(subscription: Mapping) -> bool:
    """A fixed end (a refund, a Support correction) before the paid period's own end, or inside a prepaid year that
    runs past it. An end exactly at the period's own end is an ordinary cancel: recorded as one, it can be undone."""
    cancel_at, period_end = subscription.get('cancel_at'), subscription.get('current_period_end')
    if not isinstance(cancel_at, int) or not isinstance(period_end, int):
        return False
    if cancel_at <= (prepaid_year.year_end(subscription) or 0):
        return True
    return cancel_at <= period_end and cancel_at != own_period_end(subscription)


def ends_without_renewal(subscription: Mapping) -> Optional[int]:
    """The fixed end of a running plan that stops by the end of the current period, or None. A cancel at the period
    end and a prepaid year cancelled at its end are not fixed ends here: the reader made those and can undo them."""
    cancel_at, period_end = subscription.get('cancel_at'), subscription.get('current_period_end')
    if not isinstance(cancel_at, int) or not isinstance(period_end, int) or cancel_at > period_end:
        return None
    if subscription.get('status') not in ('active', 'trialing') or subscription.get('cancel_at_period_end') is True:
        return None
    return None if prepaid_year.kept_end(subscription) is not None else cancel_at
