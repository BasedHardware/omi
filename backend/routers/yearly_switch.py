"""Monthly to yearly switch offer (see utils.yearly_switch). The switch itself is
POST /v1/payments/upgrade-subscription with ``switch_now``."""

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

import database.users as users_db
from config import play_billing as play_billing_config
from utils import yearly_switch
from utils import yearly_switch_price_test as price_test
from utils.other import endpoints as auth

router = APIRouter()


class YearlySwitchResponse(BaseModel):
    eligible: bool
    reason: str
    plan_id: Optional[str] = None
    price_id: Optional[str] = None
    currency: Optional[str] = None
    monthly_amount: Optional[int] = None
    yearly_amount: Optional[int] = None
    savings_amount: Optional[int] = None
    first_billing_period: Optional[bool] = None
    amount_due_today: Optional[int] = None
    renews_at: Optional[int] = None
    proration_date: Optional[int] = None
    first_year_amount: Optional[int] = Field(
        default=None, description='First year price (minor units) of the switch price test; renews at yearly_amount.'
    )
    experiment_arm: Optional[str] = Field(
        default=None,
        description='yearly-switch-price-test arm (control, first_year_199, holdout) of an eligible reader it enrolls.',
    )


@router.get('/v1/payments/yearly-switch', response_model=YearlySwitchResponse)
def get_yearly_switch_endpoint(
    preview: bool = Query(
        False, description="Include Stripe's invoice preview: the charge today and the renewal date."
    ),
    first_year_offer: bool = Query(
        False, description='The app can show the first-year price of the switch price test (first_year_amount).'
    ),
    uid: str = Depends(auth.get_current_user_uid),
    http_request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
):
    """Whether this monthly payer can switch to yearly now, and (with preview) exactly what it costs."""
    if http_request and play_billing_config.client_uses_play(
        http_request.headers.get('X-App-Platform'), http_request.headers.get('X-App-Build'), uid
    ):
        # The switch charges through Stripe, which a Google Play build never starts.
        return YearlySwitchResponse(eligible=False, reason=play_billing_config.USE_GOOGLE_PLAY)
    subscription = users_db.get_user_subscription(uid)
    subscription_id = subscription.stripe_subscription_id if subscription else None
    arm = price_test.arm(uid) if subscription_id else None
    first_year = arm == price_test.FIRST_YEAR and first_year_offer
    offer = yearly_switch.get_offer(subscription_id, preview=preview, first_year=first_year)
    if not offer.eligible:
        return YearlySwitchResponse(**offer.__dict__)
    if arm == price_test.HOLDOUT:
        # Holdout: no switch offer on any build; the arm is reported so the app records the exposure.
        return YearlySwitchResponse(eligible=False, reason=price_test.HOLDOUT, experiment_arm=arm)
    if arm == price_test.FIRST_YEAR and offer.first_year_amount is None:
        arm = None
    return YearlySwitchResponse(**offer.__dict__, experiment_arm=arm)
