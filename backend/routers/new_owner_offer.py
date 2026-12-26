"""New-owner price endpoints (see utils.new_owner_offer).

The app reads the offer when the trial paywall opens and opens the window only when it is about to
show it (a reader who never closes the paywall never starts a clock). The last-call sweep runs on
Cloud Scheduler.
"""

import logging
from dataclasses import replace
from typing import Optional

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel

from config import play_billing as play_billing_config
from utils import local_currency, mass_sends, new_owner_offer, omi_flags
from utils import paywall_decline_offer as decline_offer
from utils.cloud_tasks import verify_cloud_tasks_oidc
from utils.notification_dispatch import NotificationIntent, NotificationKind, dispatch_notification
from utils.other import endpoints as auth

logger = logging.getLogger(__name__)

router = APIRouter()
# Cloud Scheduler's sweep, mounted on the workers role like the other sweeps (app_roles).
sweep_router = APIRouter()


class NewOwnerOfferResponse(BaseModel):
    """``state``: unavailable, available (may be started), open (window running) or expired."""

    state: str
    expires_at: Optional[int] = None
    regular_amount: Optional[int] = None
    offer_amount: Optional[int] = None
    currency: Optional[str] = None
    promotion_code: Optional[str] = None
    price_id: Optional[str] = None


def _response(offer: new_owner_offer.NewOwnerOffer, currency: str) -> NewOwnerOfferResponse:
    if currency != new_owner_offer.CURRENCY and offer.state == new_owner_offer.STATE_AVAILABLE:
        offer = new_owner_offer.NewOwnerOffer(state=new_owner_offer.STATE_UNAVAILABLE, reason='currency')
    if not offer.shows_prices:
        return NewOwnerOfferResponse(
            state=offer.state, expires_at=int(offer.expires_at.timestamp()) if offer.expires_at else None
        )
    return NewOwnerOfferResponse(
        state=offer.state,
        expires_at=int(offer.expires_at.timestamp()) if offer.expires_at else None,
        regular_amount=new_owner_offer.REGULAR_AMOUNT,
        offer_amount=new_owner_offer.OFFER_AMOUNT,
        currency=new_owner_offer.CURRENCY,
        promotion_code=new_owner_offer.CHECKOUT_TOKEN,
        price_id=new_owner_offer.price_id(),
    )


@router.get('/v1/payments/new-owner-offer', response_model=NewOwnerOfferResponse, response_model_exclude_none=True)
def get_new_owner_offer_endpoint(
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_storefront_region: Optional[str] = Header(None, alias=local_currency.REGION_HEADER),
):
    """The offer as this reader sees it now. Never starts the window."""
    reader = new_owner_offer.reader_for(uid)
    offer = new_owner_offer.evaluate(reader, new_owner_offer.read_record(uid))
    return _response(offer, new_owner_offer.checkout_currency(uid, x_app_platform, x_storefront_region))


@router.post(
    '/v1/payments/new-owner-offer/start', response_model=NewOwnerOfferResponse, response_model_exclude_none=True
)
def start_new_owner_offer_endpoint(
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_storefront_region: Optional[str] = Header(None, alias=local_currency.REGION_HEADER),
):
    """Open the window as the offer is shown (idempotent); returns the date the reader is told."""
    currency = new_owner_offer.checkout_currency(uid, x_app_platform, x_storefront_region)
    reader = new_owner_offer.reader_for(uid)
    if currency != new_owner_offer.CURRENCY:
        return _response(new_owner_offer.evaluate(reader, new_owner_offer.read_record(uid)), currency)
    offer = new_owner_offer.start(
        reader,
        read_record=lambda: new_owner_offer.read_record(uid),
        create_record=lambda record: new_owner_offer.create_record(uid, record),
    )
    if offer.state == new_owner_offer.STATE_OPEN:
        logger.info(f'new-owner offer open uid={uid}')
    return _response(offer, currency)


class PaywallDeclineOfferResponse(BaseModel):
    """The arm for a reader who just backed out of the yearly checkout; no ``arm`` means not in the test
    (the shipped monthly sheet, no exposure). ``trial_days`` comes with ``long_trial``; ``new_owner_offer``
    with ``first_year_199`` (an available offer previews the expiry date; an expired window means the
    shipped monthly sheet)."""

    experiment: str
    arm: Optional[str] = None
    trial_days: Optional[int] = None
    new_owner_offer: Optional[NewOwnerOfferResponse] = None


@router.post(
    '/v1/payments/paywall-decline-offer',
    response_model=PaywallDeclineOfferResponse,
    response_model_exclude_none=True,
)
def paywall_decline_offer_endpoint(
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_app_build: Optional[str] = Header(None, alias='X-App-Build'),
    x_storefront_region: Optional[str] = Header(None, alias=local_currency.REGION_HEADER),
):
    """Legacy assignment for clients that can only show an already-open first-year offer."""
    return _paywall_decline_offer(uid, x_app_platform, x_app_build, x_storefront_region, legacy=True)


@router.post(
    '/v2/payments/paywall-decline-offer',
    response_model=PaywallDeclineOfferResponse,
    response_model_exclude_none=True,
)
def paywall_decline_offer_v2_endpoint(
    shown: bool = False,
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_app_build: Optional[str] = Header(None, alias='X-App-Build'),
    x_storefront_region: Optional[str] = Header(None, alias=local_currency.REGION_HEADER),
):
    """Read the assignment without starting a window. Send ``shown=true`` after showing the first-year
    sheet to open its window idempotently."""
    return _paywall_decline_offer(uid, x_app_platform, x_app_build, x_storefront_region, shown=shown)


def _paywall_decline_offer(
    uid: str,
    platform: Optional[str],
    build: Optional[str],
    region: Optional[str],
    *,
    legacy: bool = False,
    shown: bool = False,
) -> PaywallDeclineOfferResponse:
    facts: list[new_owner_offer.Reader] = []
    currencies: list[str] = []

    def reader() -> new_owner_offer.Reader:
        if not facts:
            facts.append(new_owner_offer.reader_for(uid))
        return facts[0]

    def currency() -> str:
        if not currencies:
            currencies.append(new_owner_offer.checkout_currency(uid, platform, region))
        return currencies[0]

    decision = decline_offer.decide(
        uid,
        resolve=omi_flags.resolve,
        play_client=play_billing_config.client_uses_play(platform, build, uid),
        reader=reader,
        record=lambda: new_owner_offer.read_record(uid),
        currency=currency,
        platform=platform,
    )
    logger.info(f'paywall decline offer uid={uid} arm={decision.arm} reason={decision.reason}')
    response = PaywallDeclineOfferResponse(experiment=decline_offer.DECLINE_FLAG_KEY, arm=decision.arm)
    if decision.arm == decline_offer.LONG_TRIAL:
        response.trial_days = decline_offer.LONG_TRIAL_DAYS
    elif decision.arm == decline_offer.FIRST_YEAR:
        if legacy:
            response.arm = None
            return response
        if shown:
            offer = new_owner_offer.start(
                reader(),
                read_record=lambda: new_owner_offer.read_record(uid),
                create_record=lambda record: new_owner_offer.create_record(uid, record),
                source=decline_offer.WINDOW_SOURCE,
            )
        else:
            offer = new_owner_offer.evaluate(reader(), new_owner_offer.read_record(uid), switch_on=True)
            if offer.state == new_owner_offer.STATE_AVAILABLE:
                offer = replace(offer, expires_at=new_owner_offer.new_window()['expires_at'])
        response.new_owner_offer = _response(offer, currency())
    return response


@sweep_router.post('/v1/payments/new-owner-offer/last-call-sweep', include_in_schema=False)
def new_owner_offer_last_call_sweep(_retry_count: int = Depends(verify_cloud_tasks_oidc)):
    """Cloud Scheduler (deploy/scheduler/jobs.yaml), hourly: one push to each reader whose window closes within a day."""
    sent, failed = new_owner_offer.send_last_calls(
        new_owner_offer.due_records(),
        reader_for=new_owner_offer.reader_for,
        mark_sent=new_owner_offer.mark_last_call_sent,
        mark_redeemed=new_owner_offer.mark_redeemed,
        send=lambda uid, title, body: dispatch_notification(
            NotificationIntent(
                user_id=uid,
                title=title,
                body=body,
                source='new_owner_offer_last_call',
                kind=NotificationKind.NEW_OWNER_OFFER,
                data={'type': 'new_owner_offer'},
            )
        ),
        skip=mass_sends.skips(),
    )
    logger.info(f'new-owner last-call sweep sent={sent} failed={failed}')
    return {'sent': sent, 'failed': failed}
