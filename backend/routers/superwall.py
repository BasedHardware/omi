"""Superwall paywall attribution routes: the app hands over the SDK's transaction id, and Cloud
Tasks delivers the first report that waited for it (utils/superwall_revenue.py)."""

import logging
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, field_validator

import database.users as users_db
from utils import superwall_revenue
from utils.other import endpoints as auth

logger = logging.getLogger(__name__)
router = APIRouter()


class SuperwallTransactionRequest(BaseModel):
    # Superwall's per-purchase UUID, read by the app once the purchase has returned.
    custom_transaction_id: str
    # The Checkout session of that purchase, when the app still has it: finds the subscription
    # before the webhook has stored it on the account.
    session_id: Optional[str] = None

    @field_validator('custom_transaction_id')
    @classmethod
    def _uuid_only(cls, value: str) -> str:
        if superwall_revenue.valid_custom_transaction_id(value) is None:
            raise ValueError('custom_transaction_id must be a UUID')
        return value


class SuperwallTransactionResponse(BaseModel):
    status: superwall_revenue.AttachStatus


@router.post('/v1/payments/superwall-transaction', response_model=SuperwallTransactionResponse)
def attach_superwall_transaction(
    request: SuperwallTransactionRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'payments:superwall_transaction')),
):
    """Hand over Superwall's transaction id for the purchase the caller just made (idempotent).

    Only the caller's own newest Superwall-sold subscription is touched, and only while its first
    report to Superwall can still carry the id. Never changes the subscription's billing."""
    if not superwall_revenue.configured():
        return SuperwallTransactionResponse(status='off')
    try:
        current = users_db.get_existing_user_subscription(uid)
        status = superwall_revenue.attach_custom_transaction(
            uid,
            request.custom_transaction_id,
            session_id=request.session_id,
            customer_id=users_db.get_stripe_customer_id(uid),
            subscription_id=current.stripe_subscription_id if current else None,
        )
    except Exception as error:
        logger.warning('superwall transaction not attached error_type=%s', type(error).__name__)
        raise HTTPException(status_code=503, detail='superwall_transaction_unavailable') from None
    logger.info('superwall transaction status=%s', status)
    return SuperwallTransactionResponse(status=status)


@router.post('/v2/internal/superwall/first-report', include_in_schema=False)
async def superwall_first_report_task(
    body: dict = Body(...), attempt: int = Depends(superwall_revenue.verify_held_report_task)
):
    """Cloud Tasks: send the first report that waited for Superwall's transaction id. A 503 makes
    Cloud Tasks deliver again; every other outcome is final."""
    stripe_event_id = body.get('stripe_event_id')
    if not isinstance(stripe_event_id, str) or not stripe_event_id.startswith('evt_'):
        return {'status': 'malformed'}
    try:
        status = await superwall_revenue.send_held_first_report(stripe_event_id, attempt)
    except superwall_revenue.HeldReportRetry:
        raise HTTPException(status_code=503, detail='superwall_first_report_retry') from None
    logger.info('superwall first report status=%s', status)
    return {'status': status}
