"""Shopify prepaid Omi Pro grants: webhook processing, claim email, 1-tap claim and email auto-claim.

The switch is ``config.shopify_prepaid_grant.mode()``. Raw claim tokens exist only in the email
link: Firestore keeps their SHA-256 and logs never carry them.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from config import shopify_prepaid_grant as grant_config
from database import action_items as action_items_db
from database import conversations as conversations_db
from database import memories as memories_db
from database import shopify_prepaid_grants as grants_db
from database.auth import get_user_from_uid
from database.redis_db import set_credits_invalidation_signal
from models.users import PlanType
from utils.email.lifecycle import LIFECYCLE_FROM_ADDRESS, RESEND_API_URL
from utils.log_sanitizer import sanitize
from utils.subscription import get_plan_display_name

logger = logging.getLogger(__name__)

# Bound per line item: a Shopify order never needs more units than this for a gift purchase.
MAX_UNITS_PER_LINE = 10

INVALID_TOKEN = 'invalid_token'
ALREADY_CLAIMED = 'already_claimed'
GRANT_REVOKED = 'grant_revoked'
HAS_PLAN = 'has_plan'


class WebhookError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class ClaimError(Exception):
    def __init__(self, status_code: int, reason: str):
        super().__init__(reason)
        self.status_code = status_code
        self.reason = reason


def _verified_order(raw_body: bytes, hmac_header: Optional[str]) -> dict:
    secret = grant_config.webhook_secret()
    if not secret:
        raise WebhookError(503, 'webhook secret not configured')
    if not grant_config.verify_hmac(raw_body, hmac_header, secret):
        raise WebhookError(401, 'invalid signature')
    try:
        order = json.loads(raw_body)
    except ValueError as error:
        raise WebhookError(400, 'invalid payload') from error
    if not isinstance(order, dict) or not (order.get('id') or order.get('order_id')):
        raise WebhookError(400, 'invalid payload')
    return order


def eligible_units(order: dict, mode_value: str) -> list[tuple[str, str]]:
    """``(grant_id, sku)`` for each eligible unit: ``{order_id}_{line_item_id}_{unit}``, unit counted from 1."""
    skus = grant_config.eligible_skus(mode_value)
    order_id = str(order['id'])
    units: list[tuple[str, str]] = []
    for index, item in enumerate(order.get('line_items') or []):
        if not isinstance(item, dict):
            continue
        sku = (item.get('sku') or '').strip()
        if sku not in skus:
            continue
        line_id = str(item.get('id') or index)
        quantity = item.get('quantity')
        count = quantity if isinstance(quantity, int) and not isinstance(quantity, bool) else 1
        for unit in range(1, min(max(count, 0), MAX_UNITS_PER_LINE) + 1):
            units.append((f'{order_id}_{line_id}_{unit}', sku))
    return units


def _order_email(order: dict) -> Optional[str]:
    for key in ('email', 'contact_email'):
        value = order.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    customer = order.get('customer')
    if isinstance(customer, dict) and isinstance(customer.get('email'), str) and customer['email'].strip():
        return customer['email'].strip()
    return None


def claim_link(raw_token: str) -> str:
    return f'{grant_config.CLAIM_URL}?token={raw_token}'


def _email_html(link: str) -> str:
    return (
        '<p>Thanks for your Omi order. It includes one month of Omi Pro, on us.</p>'
        f'<p><a href="{link}">Claim your free month of Omi Pro</a></p>'
        '<p>Open the link on the phone where you use the Omi app and sign in. '
        'If you sign in to Omi with this email address, your month is added automatically.</p>'
    )


def send_claim_email(grant_id: str, to_email: str, raw_token: str) -> bool:
    """One transactional Resend email per grant. Resend dedupes retries on the grant's idempotency key."""
    api_key = (os.environ.get('RESEND_API_KEY') or '').strip()
    if not api_key:
        logger.warning('shopify grant email not configured grant=%s', grant_id)
        return False
    payload = {
        'from': f'Omi <{LIFECYCLE_FROM_ADDRESS}>',
        'to': [to_email],
        'subject': 'Your free month of Omi Pro',
        'html': _email_html(claim_link(raw_token)),
    }
    try:
        response = httpx.post(
            RESEND_API_URL,
            json=payload,
            headers={'Authorization': f'Bearer {api_key}', 'Idempotency-Key': f'shopify-grant-{grant_id}'},
            timeout=15.0,
        )
    except httpx.HTTPError as error:
        logger.warning('shopify grant email failed grant=%s: %s', grant_id, type(error).__name__)
        return False
    if response.status_code >= 400:
        logger.warning(
            'shopify grant email rejected grant=%s status=%s body=%s',
            grant_id,
            response.status_code,
            sanitize(response.text),
        )
        return False
    return True


def process_orders_paid(raw_body: bytes, hmac_header: Optional[str]) -> dict:
    mode_value = grant_config.mode()
    if mode_value == 'off':
        return {'status': 'disabled'}
    order = _verified_order(raw_body, hmac_header)
    if not order.get('id'):
        raise WebhookError(400, 'invalid payload')
    units = eligible_units(order, mode_value)
    if not units:
        return {'status': 'ignored'}
    live = grant_config.is_live(mode_value)
    email = _order_email(order)
    email_hash = grant_config.email_hash(email)
    order_id = str(order['id'])
    created = 0
    for grant_id, sku in units:
        plan, days = grant_config.SKU_GRANTS[sku]
        raw_token = secrets.token_urlsafe(24)
        document: dict[str, Any] = {
            'order_id': order_id,
            'order_name': str(order.get('name') or ''),
            'sku': sku,
            'plan': plan,
            'days': days,
            'email_hash': email_hash,
            'claim_token_hash': grant_config.token_hash(raw_token),
            'status': grant_config.STATUS_UNCLAIMED,
            'created_at': datetime.now(timezone.utc),
            'mode': mode_value,
            'shadow': not live,
        }
        if not grants_db.create_grant(grant_id, document):
            existing = grants_db.get_grant(grant_id) or {}
            if not (live and existing.get('shadow') and existing.get('status') == grant_config.STATUS_UNCLAIMED):
                continue
            grants_db.replace_grant(grant_id, document)
        created += 1
        logger.info('shopify grant recorded grant=%s order=%s sku=%s mode=%s', grant_id, order_id, sku, mode_value)
        if live and email:
            sent = send_claim_email(grant_id, email, raw_token)
            try:
                grants_db.set_email_status(grant_id, 'sent' if sent else 'failed')
            except Exception as error:
                logger.warning('shopify grant email status write failed grant=%s: %s', grant_id, type(error).__name__)
    return {'status': 'recorded', 'grants': created}


def _refund_matches_grant(payload: dict, grant_id: str, grant: dict) -> bool:
    """Full order refund/cancel revokes every grant; partial refund revokes only if hardware or the grant line was refunded."""
    refund_items = payload.get('refund_line_items')
    if not isinstance(refund_items, list) or not refund_items:
        return True
    parts = grant_id.split('_')
    grant_line_id = parts[1] if len(parts) >= 3 else None
    grant_sku = (grant.get('sku') or '').strip().lower()
    for entry in refund_items:
        if not isinstance(entry, dict):
            return True
        line_id = entry.get('line_item_id')
        line_item = entry.get('line_item') if isinstance(entry.get('line_item'), dict) else {}
        if line_id is None:
            line_id = line_item.get('id')
        if grant_line_id and line_id is not None and str(line_id) == grant_line_id:
            return True
        sku = (line_item.get('sku') or '').strip().lower()
        if sku == 'omi' or (grant_sku and sku == grant_sku):
            return True
    return False


def process_orders_refunded(raw_body: bytes, hmac_header: Optional[str]) -> dict:
    if grant_config.mode() == 'off':
        return {'status': 'disabled'}
    payload = _verified_order(raw_body, hmac_header)
    # A refunds/create payload carries ``order_id``; an orders/* payload carries the order as ``id``.
    order_id = str(payload.get('order_id') or payload['id'])
    revoked = 0
    for grant_id, grant in grants_db.grants_for_order(order_id):
        if not _refund_matches_grant(payload, grant_id, grant):
            continue
        previous, revoked_uid = grants_db.revoke_grant(grant_id)
        if previous and previous != 'revoked':
            revoked += 1
            logger.info('shopify grant revoked grant=%s order=%s previous=%s', grant_id, order_id, previous)
        if revoked_uid:
            set_credits_invalidation_signal(revoked_uid)
    return {'status': 'revoked' if revoked else 'ignored', 'grants': revoked}


def _result(ends_at: Optional[int], days: int = 30) -> dict:
    if not ends_at:
        raise ClaimError(400, INVALID_TOKEN)
    months = max(1, round(days / 30)) if days > 0 else 1
    return {
        'status': 'claimed',
        'plan': get_plan_display_name(PlanType.unlimited_v2),
        'ends_at': ends_at,
        'months': months,
    }


def after_claim(uid: str) -> None:
    """What a paid upgrade does once stored: refresh live credits and unlock free-tier-locked content."""
    try:
        set_credits_invalidation_signal(uid)
        conversations_db.unlock_all_conversations(uid)
        memories_db.unlock_all_memories(uid)
        action_items_db.unlock_all_action_items(uid)
    except Exception as error:
        logger.warning('shopify grant post-claim unlock failed uid=%s: %s', uid, type(error).__name__)


def _claimable_in_mode(grant: dict, mode_value: str) -> bool:
    return grant.get('sku') in grant_config.eligible_skus(mode_value) and not grant.get('shadow')


def claim_with_token(uid: str, raw_token: str) -> dict:
    """1-tap claim. Same reader retrying gets the first result; anyone else gets a reason code."""
    mode_value = grant_config.mode()
    found = grants_db.grant_for_token_hash(grant_config.token_hash(raw_token.strip()))
    if not found or not _claimable_in_mode(found[1], mode_value):
        raise ClaimError(400, INVALID_TOKEN)
    grant_id, grant = found
    days = int(grant.get('days') or 30)
    outcome, ends_at = grants_db.claim_grant(grant_id, uid, method='token')
    if outcome == grants_db.CLAIMED:
        logger.info('shopify grant claimed grant=%s uid=%s method=token', grant_id, uid)
        after_claim(uid)
        return _result(ends_at, days)
    if outcome == grants_db.ALREADY_MINE:
        return _result(ends_at, days)
    if outcome == grants_db.ALREADY_CLAIMED:
        raise ClaimError(409, ALREADY_CLAIMED)
    if outcome == grants_db.REVOKED:
        raise ClaimError(409, GRANT_REVOKED)
    if outcome == grants_db.HAS_PLAN:
        raise ClaimError(409, HAS_PLAN)
    raise ClaimError(400, INVALID_TOKEN)


def _verified_email(uid: str) -> Optional[str]:
    user = get_user_from_uid(uid)
    if not user or user.get('email_verified') is not True:
        return None
    email = user.get('email')
    return email if isinstance(email, str) and email.strip() else None


def _created_key(row: tuple[str, dict]) -> float:
    created = row[1].get('created_at')
    return created.timestamp() if isinstance(created, datetime) else float('inf')


def auto_claim_for_user(uid: str) -> bool:
    """Claim the oldest unclaimed grant whose order email is this user's verified email.

    The caller has already seen that the user has no paid plan; the claim transaction checks again.
    Returns True only when a grant was claimed. Shadow mode logs matches and claims nothing.
    """
    mode_value = grant_config.mode()
    if mode_value == 'off' or not grants_db.claim_auto_check_slot(uid):
        return False
    email_hash = grant_config.email_hash(_verified_email(uid))
    if not email_hash:
        return False
    rows = [
        row
        for row in grants_db.grants_for_email_hash(email_hash)
        if row[1].get('status') == grant_config.STATUS_UNCLAIMED
    ]
    if mode_value == 'shadow':
        for grant_id, grant in rows:
            logger.info(
                'shopify grant shadow auto-match uid=%s grant_id=%s order_id=%s', uid, grant_id, grant.get('order_id')
            )
        return False
    for grant_id, _ in sorted((row for row in rows if _claimable_in_mode(row[1], mode_value)), key=_created_key):
        outcome, _ = grants_db.claim_grant(grant_id, uid, method='auto_email')
        if outcome == grants_db.CLAIMED:
            logger.info('shopify grant claimed grant=%s uid=%s method=auto_email', grant_id, uid)
            return True
        if outcome == grants_db.HAS_PLAN:
            return False
    return False
