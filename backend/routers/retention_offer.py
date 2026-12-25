"""Cancel-flow stay offer endpoints (utils.retention_offer) and the cancel-flow offer test (utils.cancel_flow_offer)."""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, model_serializer

import database.users as users_db
from utils import cancel_flow_offer, omi_flags, retention_offer, unpaid_cancellation
from utils.log_sanitizer import sanitize
from utils.other import endpoints as auth

logger = logging.getLogger(__name__)

router = APIRouter()


class RetentionOfferResponse(BaseModel):
    eligible: bool
    percent_off: int
    duration_months: int
    regular_amount: Optional[int] = None
    discounted_amount: Optional[int] = None
    currency: Optional[str] = None
    # Shown word for word instead of "active until <renewal date>" while the running period is unpaid.
    cancel_notice: Optional[str] = None

    @model_serializer(mode='wrap')
    def omit_missing_notice(self, handler):
        data = handler(self)
        if data.get('cancel_notice') is None:
            data.pop('cancel_notice', None)
        return data


def _response(offer: retention_offer.RetentionOffer) -> RetentionOfferResponse:
    return RetentionOfferResponse(
        eligible=offer.eligible,
        percent_off=offer.percent_off,
        duration_months=offer.duration_months,
        regular_amount=offer.regular_amount,
        discounted_amount=offer.discounted_amount,
        currency=offer.currency,
    )


@router.get('/v1/payments/retention-offer', response_model=RetentionOfferResponse)
def get_retention_offer_endpoint(
    uid: str = Depends(auth.get_current_user_uid),
    locale: Optional[str] = None,  # BCP 47 tag; unknown ones read English
):
    """The stay offer shown on the last cancel step; ineligible readers get eligible=false."""
    subscription = users_db.get_user_subscription(uid)
    subscription_id = subscription.stripe_subscription_id if subscription else None
    response = _response(retention_offer.get_offer(subscription_id))
    response.cancel_notice = unpaid_cancellation.notice(uid, subscription_id, locale)
    return response


@router.post('/v1/payments/retention-offer', response_model=RetentionOfferResponse)
def accept_retention_offer_endpoint(uid: str = Depends(auth.get_current_user_uid)):
    """Apply the stay offer and keep the subscription renewing."""
    subscription = users_db.get_user_subscription(uid)
    if not subscription or not subscription.stripe_subscription_id:
        raise HTTPException(status_code=400, detail="No active Stripe subscription found.")
    try:
        offer = retention_offer.accept(subscription.stripe_subscription_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=f"Offer not available: {exc}")
    except Exception as e:
        logger.error(f"Error applying retention offer: {sanitize(str(e))}")
        raise HTTPException(status_code=500, detail="Could not apply the offer. Please try again.")
    # Firestore's cancel_at_period_end is written only by Stripe's customer.subscription.updated
    # webhook, which fires for this write too. Writing it here could race a later cancellation.
    logger.info(f"Retention offer accepted uid={uid}")
    return _response(offer)


class CancelFlowOfferResponse(BaseModel):
    """The cancel-flow test for this reader and reason. No ``arm`` means not in the test: today's screen, no
    exposure. ``control`` shows today's screen with an exposure; ``offer`` comes with the terms to show.
    Amounts are USD minor units, dates epoch seconds."""

    experiment: str
    arm: Optional[str] = None
    offer: Optional[str] = None
    group: Optional[str] = None
    trial_end: Optional[int] = None
    extension_days: Optional[int] = None
    first_year_amount: Optional[int] = None
    monthly_equivalent_amount: Optional[int] = None
    renewal_amount: Optional[int] = None
    charge_date: Optional[int] = None
    currency: Optional[str] = None


class CancelFlowOfferRequest(BaseModel):
    reason: Optional[str] = None


def _cancel_flow_response(arm: Optional[str], terms: Optional[cancel_flow_offer.Terms]) -> CancelFlowOfferResponse:
    response = CancelFlowOfferResponse(experiment=cancel_flow_offer.OFFER_FLAG_KEY, arm=arm)
    if arm == cancel_flow_offer.OFFER and terms is not None:
        response.offer = terms.offer
        response.group = terms.group
        response.trial_end = terms.trial_end
        response.extension_days = terms.extension_days
        response.first_year_amount = terms.first_year_amount
        response.monthly_equivalent_amount = terms.monthly_equivalent_amount
        response.renewal_amount = terms.renewal_amount
        response.charge_date = terms.charge_date
        response.currency = terms.currency
    return response


@router.get('/v1/payments/cancel-flow-offer', response_model=CancelFlowOfferResponse, response_model_exclude_none=True)
def get_cancel_flow_offer_endpoint(reason: Optional[str] = None, uid: str = Depends(auth.get_current_user_uid)):
    """Asked on the last cancel step with the chosen reason; the only place a reader is assigned an arm."""
    subscription = users_db.get_user_subscription(uid)
    subscription_id = subscription.stripe_subscription_id if subscription else None
    decision = cancel_flow_offer.decide(
        uid,
        reason,
        resolve=omi_flags.resolve,
        terms=lambda: cancel_flow_offer.terms_for(subscription_id, reason),
        paywall_tests=lambda: users_db.get_onboarding_paywall_test_arms(uid),
    )
    logger.info(f'cancel flow offer uid={uid} arm={decision.arm} reason={decision.reason}')
    return _cancel_flow_response(decision.arm, decision.terms)


@router.post('/v1/payments/cancel-flow-offer', response_model=CancelFlowOfferResponse, response_model_exclude_none=True)
def accept_cancel_flow_offer_endpoint(
    request: CancelFlowOfferRequest = CancelFlowOfferRequest(), uid: str = Depends(auth.get_current_user_uid)
):
    """Apply the offer the GET showed. The server re-decides; it never takes terms from the app."""
    subscription = users_db.get_user_subscription(uid)
    if not subscription or not subscription.stripe_subscription_id:
        raise HTTPException(status_code=400, detail="No active Stripe subscription found.")
    try:
        terms = cancel_flow_offer.accept(
            uid,
            subscription.stripe_subscription_id,
            request.reason,
            omi_flags.resolve,
            lambda: users_db.get_onboarding_paywall_test_arms(uid),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=f"Offer not available: {exc}")
    except Exception as e:
        logger.error(f"Error applying cancel flow offer: {sanitize(str(e))}")
        raise HTTPException(status_code=500, detail="Could not apply the offer. Please try again.")
    # Firestore follows from Stripe's customer.subscription.updated webhook, as for the stay offer.
    logger.info(f'Cancel flow offer accepted uid={uid} offer={terms.offer}')
    return _cancel_flow_response(cancel_flow_offer.OFFER, terms)
