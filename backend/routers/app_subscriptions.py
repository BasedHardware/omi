"""The marketplace-app subscriptions a person pays for, whether or not the app is still offered.

The app page is hidden once an app is rejected or deleted, so billing cannot be found through it. Ending one
stays ``DELETE /v1/apps/{app_id}/subscription``, which never looks at the app itself.
"""

import logging
from typing import Any, List, Optional

import stripe
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from database.apps import get_app_by_id_db
from utils.app_subscription_stops import billing_app_subscriptions, end_date
from utils.other import endpoints as auth

logger = logging.getLogger(__name__)

router = APIRouter()

_PLAN_SUFFIX = ' Monthly Plan'
# Shown when the app is gone and its name cannot be read: the person must still see and end what they pay.
_NO_NAME = 'App subscription'


class PaidAppSubscription(BaseModel):
    app_id: str
    name: str
    amount: int
    currency: str
    interval: Optional[str] = None
    # The day it ends when ``ends`` is set, else the day of the next charge.
    current_period_end: Optional[int] = None
    # Every subscription this person holds for the app in this currency is already set to end.
    ends: bool


class PaidAppSubscriptionsResponse(BaseModel):
    subscriptions: List[PaidAppSubscription]


def _name(app_id: str, price: Any) -> str:
    """The app's own name; for a deleted app the name on the receipts."""
    app = get_app_by_id_db(app_id)
    if app and app.get('name'):
        return app['name']
    try:
        return stripe.Product.retrieve(price['product'])['name'].removesuffix(_PLAN_SUFFIX)
    except stripe.StripeError as error:
        logger.warning('App subscription listed without its name: %s', type(error).__name__)
        return _NO_NAME


@router.get('/v1/app-subscriptions', tags=['v1'], response_model=PaidAppSubscriptionsResponse)
def list_app_subscriptions(
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'payments:app_subscriptions')),
):
    try:
        by_app: dict[tuple[str, str], PaidAppSubscription] = {}
        for app_id, subscription in billing_app_subscriptions(uid):
            item = subscription['items']['data'][0]
            price = item['price']
            amount = (price['unit_amount'] or 0) * (item.get('quantity') or 1)
            end = end_date(subscription)
            ends, day = end is not None, end or subscription['current_period_end']
            known = by_app.get((app_id, price['currency']))
            if known:
                # Each purchase makes its own subscription, and ending the app's billing ends them all.
                known.amount += amount
                known.ends = known.ends and ends
                known.current_period_end = max(known.current_period_end or 0, day)
                continue
            by_app[app_id, price['currency']] = PaidAppSubscription(
                app_id=app_id,
                name=_name(app_id, price),
                amount=amount,
                currency=price['currency'],
                interval=(price.get('recurring') or {}).get('interval'),
                current_period_end=day,
                ends=ends,
            )
    except stripe.StripeError as error:
        # An empty list would say "you pay for nothing".
        logger.error('App subscription list unavailable: %s', type(error).__name__)
        raise HTTPException(status_code=503, detail='Subscriptions could not be read. Please try again.') from error
    return PaidAppSubscriptionsResponse(subscriptions=list(by_app.values()))
