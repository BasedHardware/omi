"""Shopify prepaid Omi Pro grants: webhook processing, claim email, 1-tap claim and email auto-claim.

The switch is ``config.shopify_prepaid_grant.mode()``. Raw claim tokens (``OMS-XXXX-XXXX-XXXX``)
exist only in the email, as the link and as a typeable code: Firestore keeps the SHA-256 of their
canonical form and logs never carry them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
import stripe

from config import shopify_prepaid_grant as grant_config
from config.subscription_promo import PROMO_FIELD
from database import action_items as action_items_db
from database import conversations as conversations_db
from database import memories as memories_db
from database import shopify_prepaid_grants as grants_db
from database import users as users_db
from database.auth import get_user_from_uid
from database.firestore_read_scope import request_read_budget
from database.redis_db import set_credits_invalidation_signal
from models.users import PlanType
from utils import checkout_guard, prepaid_trial, stripe_uid_heal, subscription_mutation
from utils.billing_reads import read_billing_db, read_billing_stripe
from utils.email.lifecycle import LIFECYCLE_FROM_ADDRESS, RESEND_API_URL
from utils.executors import db_executor, run_blocking, start_background_task, stripe_executor
from utils.log_sanitizer import sanitize
from utils.other.list_budget import ListReadBudget
from utils.subscription import get_plan_display_name

logger = logging.getLogger(__name__)

# Bound per line item: a Shopify order never needs more units than this for a gift purchase.
MAX_UNITS_PER_LINE = 10

# The card check on a plan read never takes more of that read's time than this.
CARD_CHECK_SECONDS = 6.0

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


def eligible_units(order: dict, mode_value: str) -> list[tuple[str, str, str, int]]:
    """``(grant_id, canonical_key, plan, days)`` per eligible unit: ``{order_id}_{line_item_id}_{unit}``."""
    order_id = str(order['id'])
    units: list[tuple[str, str, str, int]] = []
    for index, item in enumerate(order.get('line_items') or []):
        if not isinstance(item, dict):
            continue
        resolved = grant_config.resolve_line_item_grant(item, mode_value)
        if resolved is None:
            continue
        grant_key, plan, days = resolved
        line_id = str(item.get('id') or index)
        quantity = item.get('quantity')
        count = quantity if isinstance(quantity, int) and not isinstance(quantity, bool) else 1
        for unit in range(1, min(max(count, 0), MAX_UNITS_PER_LINE) + 1):
            units.append((f'{order_id}_{line_id}_{unit}', grant_key, plan, days))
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


def _term_label(days: int) -> str:
    if days == 30:
        return 'one month'
    if days == 90:
        return '3 months'
    if days == 365:
        return '1 year'
    if days == 730:
        return '2 years'
    months = max(1, round(days / 30)) if days > 0 else 1
    return 'one month' if months == 1 else f'{months} months'


def _email_subject(days: int, *, is_free_pilot: bool) -> str:
    if days == 30 and is_free_pilot:
        return 'Your free month of Omi Pro'
    if days == 30:
        return 'Your month of Omi Pro'
    return f'Your {_term_label(days)} of Omi Pro'


def _email_html(raw_token: str, *, days: int = 30, is_free_pilot: bool = True) -> str:
    if days == 30 and is_free_pilot:
        return (
            '<p>Thanks for your Omi order. It includes one month of Omi Pro, on us.</p>'
            f'<p><a href="{claim_link(raw_token)}">Claim your free month of Omi Pro</a></p>'
            f'<p>Or open Omi \u2192 Restore Purchases \u2192 Enter code: <strong>{raw_token}</strong></p>'
            '<p>Open the link on the phone where you use the Omi app and sign in. '
            'If you sign in to Omi with this email address, your month is added automatically.</p>'
        )
    term = _term_label(days)
    return (
        f'<p>Thanks for your Omi order. It includes {term} of Omi Pro.</p>'
        f'<p><a href="{claim_link(raw_token)}">Claim your {term} of Omi Pro</a></p>'
        f'<p>Or open Omi \u2192 Restore Purchases \u2192 Enter code: <strong>{raw_token}</strong></p>'
        '<p>Open the link on the phone where you use the Omi app and sign in. '
        'If you sign in to Omi with this email address, your plan is added automatically.</p>'
    )


def send_claim_email(
    grant_id: str, to_email: str, raw_token: str, *, days: int = 30, is_free_pilot: bool = True
) -> bool:
    """One transactional Resend email per grant token. Resend dedupes retries of the same token."""
    api_key = (os.environ.get(grant_config.RESEND_KEY_ENV) or '').strip()
    if not api_key:
        logger.warning('shopify grant email not configured grant=%s', grant_id)
        return False
    payload = {
        'from': f'Omi <{LIFECYCLE_FROM_ADDRESS}>',
        'to': [to_email],
        'subject': _email_subject(days, is_free_pilot=is_free_pilot),
        'html': _email_html(raw_token, days=days, is_free_pilot=is_free_pilot),
    }
    # A resend after a failure carries a fresh token, so it needs its own key.
    idempotency_key = f'shopify-grant-{grant_id}-{grant_config.token_hash(raw_token)[:16]}'
    try:
        response = httpx.post(
            RESEND_API_URL,
            json=payload,
            headers={'Authorization': f'Bearer {api_key}', 'Idempotency-Key': idempotency_key},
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


def _email_grant(grant_id: str, email: str, raw_token: str, *, days: int = 30, is_free_pilot: bool = True) -> bool:
    """Send the claim email; True only when it went out and the grant still stores its token.

    A concurrent redelivery can rotate the token while this send is in flight. Then this email's token is dead,
    so it must not mark the grant 'sent' (which would block every later rotation); the webhook answers 502 and a
    redelivery mails a live token.
    """
    sent = send_claim_email(grant_id, email, raw_token, days=days, is_free_pilot=is_free_pilot)
    try:
        current = grants_db.set_email_status_if_token(
            grant_id, 'sent' if sent else 'failed', grant_config.token_hash(raw_token)
        )
    except Exception as error:
        logger.warning('shopify grant email status write failed grant=%s: %s', grant_id, type(error).__name__)
        return sent
    if sent and not current:
        logger.warning('shopify grant email token superseded grant=%s', grant_id)
    return sent and current


def process_orders_paid(raw_body: bytes, hmac_header: Optional[str]) -> dict:
    """Record one grant per eligible unit and email its claim link and code.

    A failed email answers 502 so Shopify redelivers; a redelivery mints a fresh token for every
    unclaimed grant whose email was not sent and sends again.
    """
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
    unsent = 0
    for grant_id, sku, plan, days in units:
        is_free_pilot = sku in grant_config.PILOT_SKUS
        raw_token = grant_config.new_claim_token()
        token_hash = grant_config.token_hash(raw_token)
        document: dict[str, Any] = {
            'order_id': order_id,
            'order_name': str(order.get('name') or ''),
            'sku': sku,
            'plan': plan,
            'days': days,
            'email_hash': email_hash,
            'claim_token_hash': token_hash,
            'status': grant_config.STATUS_UNCLAIMED,
            'created_at': datetime.now(timezone.utc),
            'mode': mode_value,
            'shadow': not live,
        }
        if not grants_db.create_grant(grant_id, document):
            existing = grants_db.get_grant(grant_id) or {}
            if live and existing.get('shadow') and existing.get('status') == grant_config.STATUS_UNCLAIMED:
                grants_db.replace_grant(grant_id, document)
            else:
                # Redelivery: resend only an unsent claim, under a fresh token.
                if live and email and grants_db.rotate_claim_token(grant_id, token_hash):
                    logger.info('shopify grant email resend grant=%s order=%s', grant_id, order_id)
                    unsent += not _email_grant(grant_id, email, raw_token, days=days, is_free_pilot=is_free_pilot)
                continue
        created += 1
        logger.info('shopify grant recorded grant=%s order=%s sku=%s mode=%s', grant_id, order_id, sku, mode_value)
        if live and email:
            unsent += not _email_grant(grant_id, email, raw_token, days=days, is_free_pilot=is_free_pilot)
    if unsent:
        raise WebhookError(502, 'claim email not sent')
    return {'status': 'recorded', 'grants': created}


FULL_REFUND_STATUSES = ('refunded', 'voided')
HARDWARE_SKU = 'omi'


def _quantity(entry: dict) -> int:
    quantity = entry.get('quantity')
    return quantity if isinstance(quantity, int) and not isinstance(quantity, bool) and quantity > 0 else 1


def _refunds(payload: dict) -> list[dict]:
    """A refunds/create payload is one refund; an order payload carries them under ``refunds``."""
    if 'refund_line_items' in payload:
        return [payload]
    refunds = payload.get('refunds')
    return [refund for refund in refunds if isinstance(refund, dict)] if isinstance(refunds, list) else []


def _grant_line(grant_id: str) -> Optional[str]:
    parts = grant_id.split('_')
    return parts[1] if len(parts) >= 3 else None


def _pick(rows: list[tuple[str, dict]], count: int, refund_id: Optional[str]) -> list[str]:
    """Up to ``count`` grants for one refund: ones it already revoked first, then unclaimed, then claimed."""
    if count <= 0:
        return []
    already = [g for g, grant in rows if refund_id and grant.get('revoked_by_refund') == refund_id]
    live = [(g, grant) for g, grant in rows if grant.get('status') != grant_config.STATUS_REVOKED]
    live.sort(key=lambda row: (row[1].get('status') != grant_config.STATUS_UNCLAIMED, row[0]))
    picked = already[:count]
    return picked + [g for g, _ in live[: count - len(picked)]]


def _grants_to_revoke(payload: dict, rows: list[tuple[str, dict]]) -> list[tuple[str, Optional[str]]]:
    """``(grant_id, refund_id)`` pairs. Cancelled or fully refunded: every grant. A partial refund revokes
    one grant per refunded unit of its grant line. Hardware returns revoke only bundled free
    months. Other lines and shipping-only refunds keep every grant."""
    if payload.get('cancelled_at') or payload.get('financial_status') in FULL_REFUND_STATUSES:
        return [(grant_id, None) for grant_id, _ in rows]
    chosen: dict[str, Optional[str]] = {}
    for refund in _refunds(payload):
        refund_id = str(refund['id']) if refund.get('id') is not None else None
        per_line: dict[str, int] = {}
        hardware = 0
        for entry in refund.get('refund_line_items') or []:
            if not isinstance(entry, dict):
                continue
            raw_line_item = entry.get('line_item')
            line_item: dict = raw_line_item if isinstance(raw_line_item, dict) else {}
            line_id = entry.get('line_item_id', line_item.get('id'))
            sku = (line_item.get('sku') or '').strip().lower()
            raw_variant = line_item.get('variant_id')
            variant_key = (
                f'{grant_config.VARIANT_KEY_PREFIX}{str(raw_variant).strip()}'.lower()
                if raw_variant is not None and not isinstance(raw_variant, bool)
                else ''
            )
            if sku == HARDWARE_SKU:
                hardware += _quantity(entry)
                continue
            for grant_id, grant in rows:
                grant_sku = (grant.get('sku') or '').strip().lower()
                if (
                    (line_id is not None and str(line_id) == _grant_line(grant_id))
                    or (sku and sku == grant_sku)
                    or (variant_key and variant_key == grant_sku)
                ):
                    line = _grant_line(grant_id) or grant_id
                    per_line[line] = per_line.get(line, 0) + _quantity(entry)
                    break
        open_rows = [row for row in rows if row[0] not in chosen]
        for line, count in per_line.items():
            line_rows = [row for row in open_rows if (_grant_line(row[0]) or row[0]) == line]
            for grant_id in _pick(line_rows, count, refund_id):
                chosen[grant_id] = refund_id
        free_months = [
            row for row in open_rows if row[0] not in chosen and row[1].get('sku') in grant_config.PILOT_SKUS
        ]
        for grant_id in _pick(free_months, hardware, refund_id):
            chosen[grant_id] = refund_id
    return list(chosen.items())


def process_orders_refunded(raw_body: bytes, hmac_header: Optional[str]) -> dict:
    if grant_config.mode() == 'off':
        return {'status': 'disabled'}
    payload = _verified_order(raw_body, hmac_header)
    # A refunds/create payload carries ``order_id``; an orders/* payload carries the order as ``id``.
    order_id = str(payload.get('order_id') or payload['id'])
    revoked = 0
    for grant_id, refund_id in _grants_to_revoke(payload, grants_db.grants_for_order(order_id)):
        previous, revoked_uid = grants_db.revoke_grant(grant_id, refund_id=refund_id)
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
    return grant.get('sku') in grant_config.eligible_grant_keys(mode_value) and not grant.get('shadow')


def _active_trial(uid: str, grant_id: str) -> Optional[dict]:
    # Only replay the trial captured in the winning transaction, never discover a new target on retry.
    grant = grants_db.get_grant(grant_id) or {}
    if (
        grant.get('claimed_by_uid') == uid
        and grant.get('status') == grant_config.STATUS_CLAIMED
        and grant.get('overlapping_trial')
        and grant['ends_at'] > datetime.now(timezone.utc)
    ):
        return grant['overlapping_trial']
    return None


def _protect_grant(uid: str, grant_id: str) -> None:
    try:
        trial = _active_trial(uid, grant_id)
        if trial:
            prepaid_trial.stop_renewal(uid, trial, grant_id)
    except Exception as error:
        logger.error('prepaid_trial_recovery uid=%s receipt=%s error=%s', uid, grant_id, type(error).__name__)


def _has_plan(uid: str, user: dict, trial: Optional[dict], *, close: bool) -> bool:
    """A plan stored here or paid for by card that this grant must not be spent on top of. ``trial`` may overlap."""
    now = datetime.now(timezone.utc)
    if grant_config.has_live_paid_plan(None if trial else user.get('subscription'), user.get(PROMO_FIELD), now):
        return True

    def counts(sub: Any) -> bool:
        return sub.get('status') in stripe_uid_heal.LIVE_STATUSES and not (trial and sub.get('id') == trial['id'])

    return checkout_guard.already_bought(uid, user, counts, close=close)


async def _has_plan_now(uid: str, trial: Optional[dict]) -> bool:
    """For a claim nobody tapped: a checkout the person may be paying stays open, and the grant waits for it.

    Runs on a budget of its own, so a slow Stripe never costs the person their plan screen."""
    user = await read_billing_db(grants_db.get_owner, uid)
    outer = request_read_budget.get()
    seconds = CARD_CHECK_SECONDS if outer is None else min(CARD_CHECK_SECONDS, outer.remaining_seconds / 2)
    token = request_read_budget.set(ListReadBudget(deadline_monotonic=time.monotonic() + seconds))
    try:
        return await read_billing_stripe(_has_plan, uid, user, trial, close=False)
    finally:
        request_read_budget.reset(token)


def _claim(uid: str, grant_id: str, grant: dict, method: str) -> tuple[str, Optional[int]]:
    try:
        with subscription_mutation.claim_lock(uid):
            trial = None
            if grant.get('status') == grant_config.STATUS_UNCLAIMED:
                trial = prepaid_trial.find(uid)
                if _has_plan(uid, grants_db.get_owner(uid), trial, close=True):
                    return grants_db.HAS_PLAN, None
            result = grants_db.claim_grant(grant_id, uid, method=method, trial=trial)
            if result[0] in (grants_db.CLAIMED, grants_db.ALREADY_MINE) and subscription_mutation.trial_overlap_enabled(
                uid
            ):
                _protect_grant(uid, grant_id)
            return result
    except prepaid_trial.PlanConflict:
        return grants_db.HAS_PLAN, None
    except (subscription_mutation.Unavailable, stripe.StripeError) as error:
        raise ClaimError(503, 'try_again') from error


def claim_with_token(uid: str, raw_token: str) -> dict:
    """1-tap claim. Same reader retrying gets the first result; anyone else gets a reason code."""
    mode_value = grant_config.mode()
    found = grants_db.grant_for_token_hash(grant_config.token_hash(raw_token))
    if not found or not _claimable_in_mode(found[1], mode_value):
        raise ClaimError(400, INVALID_TOKEN)
    grant_id, grant = found
    days = int(grant.get('days') or 30)
    outcome, ends_at = _claim(uid, grant_id, grant, 'token')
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


def _auto_rows(uid: str, mode_value: str) -> list[tuple[str, dict]]:
    if mode_value == 'off' or not grants_db.claim_auto_check_slot(uid):
        return []
    email_hash = grant_config.email_hash(_verified_email(uid))
    if not email_hash:
        return []
    rows = grants_db.grants_for_email_hash(email_hash)
    if mode_value == 'shadow':
        for grant_id, grant in rows:
            if grant.get('status') == grant_config.STATUS_UNCLAIMED:
                logger.info(
                    'shopify grant shadow auto-match uid=%s grant_id=%s order_id=%s',
                    uid,
                    grant_id,
                    grant.get('order_id'),
                )
        return []
    return sorted((row for row in rows if _claimable_in_mode(row[1], mode_value)), key=_created_key)


async def _protect_auto(uid: str, grant_id: str) -> None:
    try:
        trial = await run_blocking(db_executor, _active_trial, uid, grant_id)
        if trial:
            async with subscription_mutation.exclusive_async(trial['id']):
                await run_blocking(db_executor, prepaid_trial.verify_owner, uid, trial)
                await run_blocking(stripe_executor, prepaid_trial.stop_locked, uid, trial, grant_id)
    except Exception as error:
        logger.error('prepaid_trial_recovery uid=%s receipt=%s error=%s', uid, grant_id, type(error).__name__)


def _commit_auto(uid: str, grant_id: str, trial: Optional[dict]) -> str:
    outcome, _ = grants_db.claim_grant(grant_id, uid, method='auto_email', trial=trial)
    if outcome == grants_db.CLAIMED:
        # A committed entitlement owns its unlock, even if the GET has stopped waiting.
        token = request_read_budget.set(None)
        try:
            after_claim(uid)
        finally:
            request_read_budget.reset(token)
        logger.info('shopify grant claimed grant=%s uid=%s method=auto_email', grant_id, uid)
    return outcome


async def _auto_locked(uid: str, rows: list[tuple[str, dict]]) -> bool:
    async with subscription_mutation.exclusive_async(subscription_mutation.account_key(uid)):
        for grant_id, grant in rows:
            if (
                grant.get('status') == grant_config.STATUS_CLAIMED
                and grant.get('claimed_by_uid') == uid
                and grant.get('overlapping_trial')
                and grant['overlapping_trial']['trial_end'] > datetime.now(timezone.utc).timestamp()
            ):
                await _protect_auto(uid, grant_id)
        for grant_id, grant in rows:
            if grant.get('status') != grant_config.STATUS_UNCLAIMED:
                continue
            customer = await read_billing_db(users_db.get_stripe_customer_id, uid)
            try:
                trial = await read_billing_stripe(prepaid_trial.find_for_customer, uid, customer) if customer else None
                if trial:
                    await read_billing_db(prepaid_trial.verify_owner, uid, trial)
            except prepaid_trial.PlanConflict:
                return False
            if await _has_plan_now(uid, trial):
                return False
            outcome = await read_billing_db(_commit_auto, uid, grant_id, trial)
            if outcome == grants_db.CLAIMED and not trial:
                return True
            if outcome in (grants_db.CLAIMED, grants_db.ALREADY_MINE):
                # Finish the committed mutation under the same locks outside the GET read deadline.
                token = request_read_budget.set(None)
                try:
                    await _protect_auto(uid, grant_id)
                finally:
                    request_read_budget.reset(token)
                return outcome == grants_db.CLAIMED
            if outcome == grants_db.HAS_PLAN:
                break
    return False


async def auto_claim_for_user(uid: str) -> bool:
    """Run only Stripe RPCs on the billing pool. Shadow and empty lookups use DB workers only."""
    rows = await read_billing_db(_auto_rows, uid, grant_config.mode())
    if not rows:
        return False
    if await read_billing_db(subscription_mutation.trial_overlap_enabled, uid):
        # Cancellation of the HTTP waiter must not release the lock during a transaction or Stripe write.
        task = start_background_task(_auto_locked(uid, rows), name='shopify-auto-claim')
        return await asyncio.shield(task)
    rows = [row for row in rows if row[1].get('status') == grant_config.STATUS_UNCLAIMED]
    if not rows or await _has_plan_now(uid, None):
        return False
    for grant_id, _ in rows:
        outcome = await read_billing_db(_commit_auto, uid, grant_id, None)
        if outcome in (grants_db.CLAIMED, grants_db.HAS_PLAN):
            return outcome == grants_db.CLAIMED
    return False
