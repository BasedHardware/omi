"""Reconcile a terminal consumer subscription with other customers of the same owner."""

import logging
from typing import Callable

import stripe
from fastapi import HTTPException

from config.plan_catalog import PAID_PLAN_TYPES
from models.users import Subscription
from utils import stripe_uid_heal
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
SEARCH_SETTLE_SECONDS = 300


def _search(uid: str, ended_id: str, now: int, project: Callable[[dict], Subscription | None]):
    for candidate in stripe_uid_heal.verified_candidates(uid, ended_id):
        live = candidate.to_dict()
        sub = project(live)
        if sub and sub.plan in PAID_PLAN_TYPES and (sub.current_period_end or 0) > now:
            return sub, live
    return None


def replacement(
    uid: str,
    event: dict,
    now: int,
    losing_access: bool,
    project: Callable[[dict], Subscription | None],
) -> tuple[Subscription, dict] | None:
    """Bound uncertainty by the signed event timestamp, never a sliding retry deadline."""
    ended_id = event['data']['object']['id']
    created = event.get('created')
    settling = isinstance(created, int) and -60 <= now - created < SEARCH_SETTLE_SECONDS
    unavailable = False
    for _ in range(1 if settling or not losing_access else 2):
        try:
            result = _search(uid, ended_id, now, project)
        except stripe.StripeError as exc:
            unavailable = True
            logger.warning('Stripe replacement search failed (%s)', type(exc).__name__)
        else:
            unavailable = False
            if result:
                return result
    if settling and losing_access:
        raise HTTPException(status_code=503, detail='Checking replacement subscription')
    if unavailable:
        record_fallback(
            component='other',
            from_mode='stripe_uid_heal',
            to_mode='skip_search',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
    return None
