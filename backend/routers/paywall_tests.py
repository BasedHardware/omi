"""Onboarding paywall experiment arms (see utils.onboarding_paywall_tests)."""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel

import database.users as users_db
from config import play_billing as play_billing_config
from utils import new_owner_offer, omi_flags
from utils import onboarding_paywall_tests as paywall_tests
from utils.other import endpoints as auth

logger = logging.getLogger(__name__)

router = APIRouter()


class OnboardingPaywallTestsResponse(BaseModel):
    """Each test's arm; an absent arm means the reader is not in that test (the shipped paywall, no exposure)."""

    trial_terms: Optional[str] = None
    placement: Optional[str] = None


@router.post(
    '/v1/payments/onboarding-paywall-tests',
    response_model=OnboardingPaywallTestsResponse,
    response_model_exclude_none=True,
)
def onboarding_paywall_tests_endpoint(
    assign: bool = Query(True, description='False only reads a stored arm and never enrolls the reader.'),
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_app_build: Optional[str] = Header(None, alias='X-App-Build'),
):
    """Asked by app builds that can show every arm: on the onboarding consent step and onboarding
    paywalls (``assign``), and by other trial paywalls to read the stored arm. The only place a reader
    is assigned; the arm is stored and checkout honours it."""
    arms = paywall_tests.assign(
        uid,
        resolve=omi_flags.resolve,
        platform=x_app_platform,
        play_client=play_billing_config.client_uses_play(x_app_platform, x_app_build, uid),
        reader=lambda: new_owner_offer.reader_for(uid),
        stored=lambda: users_db.get_onboarding_paywall_test_arms(uid),
        store=lambda test, record: users_db.set_paywall_test_arm(uid, test, record),
        create=assign,
    )
    logger.info(f'onboarding paywall tests uid={uid} trial_terms={arms.trial_terms} placement={arms.placement}')
    return OnboardingPaywallTestsResponse(trial_terms=arms.trial_terms, placement=arms.placement)
