"""Onboarding paywall experiment arms (see utils.onboarding_paywall_tests)."""

import logging
from datetime import timezone
from typing import Optional
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query
from pydantic import BaseModel

import database.users as users_db
from database.onboarding_paywall_tests import claim_hard_position
from database.app_review_config import should_hide_subscription_ui
from config import play_billing as play_billing_config
from models.users import PlanType
from utils import new_owner_offer, omi_flags
from utils import onboarding_paywall_tests as paywall_tests
from utils.other import endpoints as auth
from utils.product_telemetry import emit_product_event

logger = logging.getLogger(__name__)

router = APIRouter()


class OnboardingPaywallTestsResponse(BaseModel):
    """Each test's arm; an absent arm means the reader is not in that test (the shipped paywall, no exposure)."""

    trial_terms: Optional[str] = None
    placement: Optional[str] = None
    # The hard/soft, start/end test: its arm name (analytics only), and what the phone does with it.
    hard_position: Optional[str] = None
    paywall_position: Optional[str] = None
    paywall_dismissible: Optional[bool] = None


def _platform_resolve(platform: Optional[str], version: Optional[str] = None):
    """The hard/soft, start/end rule honours its platform limit for the phone that asked, as that phone's
    own flag read does, so it can run on one platform. A build or account whose subscription screens are
    hidden (App Review) is never in it: it shows no paywall, so it can be neither held nor counted.
    Neither is a version above the payload's highest released one for that platform (``max_version``):
    a build under App Review whose paywalls are not hidden still gets the shipped flow.
    Tests 1 and 3 keep their platform-blind read, the one checkout enforces."""
    named = platform.strip().lower() if isinstance(platform, str) else None
    named = named if named in omi_flags.FLAG_PLATFORMS else None

    def resolve(key: str, uid: str) -> Optional[omi_flags.Resolved]:
        if key != paywall_tests.HARD_POSITION_FLAG_KEY:
            return omi_flags.resolve(key, uid)
        rule = omi_flags.snapshot().rules.get(key)
        if rule is None or should_hide_subscription_ui(uid, platform, version):
            return None
        if not paywall_tests.within_max_version(rule.payload, named, version):
            return None
        return omi_flags.evaluate(rule, uid, named)

    return resolve


def _plan_is_free(uid: str) -> bool:
    """Fails open to "has a plan": a read that fails must release a held reader, never keep one."""
    try:
        subscription = users_db.get_user_valid_subscription(uid)
    except Exception:  # noqa: BLE001 - holding a reader on a failed read is the one outcome to avoid
        return False
    return subscription is None or subscription.plan == PlanType.basic


def _capture_assignment(uid: str, record: dict, platform, version, build) -> None:
    """Run after the response. The experiment capture client sends synchronously."""
    key = paywall_tests.HARD_POSITION_FLAG_KEY
    assigned_at = record['assigned_at'].astimezone(timezone.utc)
    # Match the app's OnboardingPaywallHardPosition.exposureVariant.
    variant = 'control' if record['arm'] == paywall_tests.SOFT_START else record['arm']
    properties = {
        '$feature_flag': key,
        '$feature_flag_response': variant,
        f'$feature/{key}': variant,
        'arm': record['arm'],
        '$insert_id': str(uuid5(NAMESPACE_URL, f'{key}/{uid}')),
        '$is_identified': True,
        'assigned_at': assigned_at.isoformat(),
        'assignment_source': 'server',
    }
    for name, value in (('platform', platform), ('app_version', version), ('app_build', build)):
        if value is not None:
            properties[name] = value
    emit_product_event(
        uid=uid, event='$feature_flag_called', properties=properties, timestamp=assigned_at, server_assigned=True
    )


@router.post(
    '/v1/payments/onboarding-paywall-tests',
    response_model=OnboardingPaywallTestsResponse,
    response_model_exclude_none=True,
)
def onboarding_paywall_tests_endpoint(
    background_tasks: BackgroundTasks,
    assign: bool = Query(True, description='False only reads a stored arm and never enrolls the reader.'),
    paywall_plan: bool = Query(
        False,
        description='True from a build that places and locks the onboarding paywall as told; only such a '
        'build is assigned to the hard/soft, start/end test.',
    ),
    paywall_after_connect: bool = False,
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_app_build: Optional[str] = Header(None, alias='X-App-Build'),
    x_app_version: Optional[str] = Header(None, alias='X-App-Version'),
):
    """Asked by app builds that can show every arm: on the onboarding consent step and onboarding
    paywalls (``assign``), and by other trial paywalls to read the stored arm. The only place a reader
    is assigned; the arm is stored and checkout honours it."""

    def store(test: str, record: dict) -> Optional[str]:
        if test != paywall_tests.HARD_POSITION_FIELD:
            users_db.set_paywall_test_arm(uid, test, record)
            return None
        winner = claim_hard_position(uid, record)
        if winner is None:
            background_tasks.add_task(_capture_assignment, uid, record, x_app_platform, x_app_version, x_app_build)
        return winner

    arms = paywall_tests.assign(
        uid,
        resolve=_platform_resolve(x_app_platform, x_app_version),
        platform=x_app_platform,
        play_client=play_billing_config.client_uses_play(x_app_platform, x_app_build, uid),
        reader=lambda: new_owner_offer.reader_for(uid),
        stored=lambda: users_db.get_onboarding_paywall_test_arms(uid),
        store=store,
        create=assign,
        paywall_plan=paywall_plan,
        paywall_after_connect=paywall_after_connect,
    )
    paywall = arms.hard_position
    dismissible = paywall.dismissible if paywall else None
    if dismissible is False and not _plan_is_free(uid):
        # A reader who has a plan (paid in a checkout the phone saw as left, or elsewhere) is never held.
        dismissible = True
    logger.info(
        f'onboarding paywall tests uid={uid} trial_terms={arms.trial_terms} placement={arms.placement} '
        f'hard_position={paywall.name if paywall else None}'
    )
    return OnboardingPaywallTestsResponse(
        trial_terms=arms.trial_terms,
        placement=arms.placement,
        hard_position=paywall.name if paywall else None,
        paywall_position=paywall.position if paywall else None,
        paywall_dismissible=dismissible,
    )
