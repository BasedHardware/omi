"""Shopify prepaid Omi Pro grants: order webhooks and the 1-tap claim (``SHOPIFY_PREPAID_GRANT_MODE``)."""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from config import shopify_prepaid_grant as grant_config
from utils.executors import db_executor, run_blocking
from utils.other import endpoints as auth
from utils.shopify_prepaid_grants import (
    ClaimError,
    WebhookError,
    claim_with_token,
    process_orders_paid,
    process_orders_refunded,
)

logger = logging.getLogger(__name__)

router = APIRouter()


async def _webhook(request: Request, hmac_header: Optional[str], process) -> dict:
    if grant_config.mode() == 'off':
        return {'status': 'disabled'}
    raw_body = await request.body()
    try:
        return await run_blocking(db_executor, process, raw_body, hmac_header)
    except WebhookError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)


@router.post('/v1/webhooks/shopify/orders-paid', tags=['v1', 'shopify', 'webhook'])
async def shopify_orders_paid_webhook(
    request: Request, x_shopify_hmac_sha256: Optional[str] = Header(None, alias='X-Shopify-Hmac-Sha256')
):
    return await _webhook(request, x_shopify_hmac_sha256, process_orders_paid)


@router.post('/v1/webhooks/shopify/orders-refunded', tags=['v1', 'shopify', 'webhook'])
async def shopify_orders_refunded_webhook(
    request: Request, x_shopify_hmac_sha256: Optional[str] = Header(None, alias='X-Shopify-Hmac-Sha256')
):
    return await _webhook(request, x_shopify_hmac_sha256, process_orders_refunded)


class ShopifyGrantClaimRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=128)


class ShopifyGrantClaimResponse(BaseModel):
    status: str
    plan: str
    ends_at: int
    months: int


@router.post('/v1/payments/shopify-grant/claim', response_model=ShopifyGrantClaimResponse)
def claim_shopify_grant_endpoint(body: ShopifyGrantClaimRequest, uid: str = Depends(auth.get_current_user_uid)):
    """Claim a Shopify prepaid month of Omi Pro from its emailed link. Errors carry a reason code as ``detail``."""
    if not grant_config.is_live(grant_config.mode()):
        raise HTTPException(status_code=404, detail='Not Found')
    auth.check_rate_limit_inline(uid, 'payments:shopify_grant_claim')
    try:
        return claim_with_token(uid, body.token)
    except ClaimError as error:
        raise HTTPException(status_code=error.status_code, detail=error.reason)
