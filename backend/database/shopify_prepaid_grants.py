"""``shopify_prepaid_grants/{grant_id}``: one cardless Omi Pro grant per eligible Shopify order unit.

Every query is a single-field equality (``order_id``, ``email_hash`` or ``claim_token_hash``), so no
composite index is needed. A claim and a revocation each run in one transaction that reads the grant
and the owner's subscription fields before writing either document.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from google.api_core.exceptions import AlreadyExists, Conflict
from google.cloud.firestore_v1 import FieldFilter, transactional

from config import pro_referral, shopify_prepaid_grant as grant_config
from config.subscription_promo import PROMO_FIELD
from database import go_paid_release, redis_db
from database._client import get_firestore_client, run_transactional
from database.fsr_read_cache import writing

logger = logging.getLogger(__name__)

COLLECTION = 'shopify_prepaid_grants'
# Same projection users_db reads for the subscription, so the cached shape stays aligned.
USER_FIELDS = ['stripe_customer_id', 'subscription', 'stripe_renewal_state', PROMO_FIELD]
AUTO_CHECK_SECONDS = 600

# Claim outcomes.
CLAIMED = 'claimed'
ALREADY_MINE = 'already_mine'
ALREADY_CLAIMED = 'already_claimed'
REVOKED = 'revoked'
HAS_PLAN = 'has_plan'
MISSING = 'missing'


def _client(firestore_client: Any | None) -> Any:
    return firestore_client if firestore_client is not None else get_firestore_client()


def _grants(client: Any) -> Any:
    return client.collection(COLLECTION)


def _epoch(value: Any) -> Optional[int]:
    if isinstance(value, datetime):
        return int(value.timestamp())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    return None


def create_grant(grant_id: str, document: dict, *, firestore_client: Any | None = None) -> bool:
    """Create the grant once. False when a grant with this id already exists (a retried webhook)."""
    try:
        _grants(_client(firestore_client)).document(grant_id).create(document)
    except (AlreadyExists, Conflict):
        return False
    return True


def replace_grant(grant_id: str, document: dict, *, firestore_client: Any | None = None) -> None:
    """Overwrite a shadow-mode record with a live grant (same order unit, recorded before the switch went live)."""
    _grants(_client(firestore_client)).document(grant_id).set(document)


def get_grant(grant_id: str, *, firestore_client: Any | None = None) -> Optional[dict]:
    snapshot = _grants(_client(firestore_client)).document(grant_id).get()
    return snapshot.to_dict() if snapshot.exists else None


def rotate_claim_token(grant_id: str, token_hash: str, *, firestore_client: Any | None = None) -> bool:
    """Replace an unsent claim token. False when the grant is gone, shadow, no longer unclaimed or already emailed."""
    client = _client(firestore_client)
    grant_ref = _grants(client).document(grant_id)

    @transactional
    def _rotate(transaction) -> bool:
        snapshot = grant_ref.get(transaction=transaction)
        grant = snapshot.to_dict() if snapshot.exists else None
        if (
            not grant
            or grant.get('shadow')
            or grant.get('status') != grant_config.STATUS_UNCLAIMED
            or grant.get('email_status') == 'sent'
        ):
            return False
        transaction.update(grant_ref, {'claim_token_hash': token_hash})
        return True

    return run_transactional(client, _rotate)


def set_email_status_if_token(
    grant_id: str, status: str, token_hash: str, *, firestore_client: Any | None = None
) -> bool:
    """Record the email outcome for the token that email carried.

    False, writing nothing, when the grant is gone, no longer unclaimed, or a concurrent redelivery has already
    rotated its token: a 'sent' mark must only ever describe the token the grant still stores.
    """
    client = _client(firestore_client)
    grant_ref = _grants(client).document(grant_id)

    @transactional
    def _set(transaction) -> bool:
        snapshot = grant_ref.get(transaction=transaction)
        grant = snapshot.to_dict() if snapshot.exists else None
        if (
            not grant
            or grant.get('status') != grant_config.STATUS_UNCLAIMED
            or grant.get('claim_token_hash') != token_hash
        ):
            return False
        transaction.update(grant_ref, {'email_status': status, 'email_status_at': datetime.now(timezone.utc)})
        return True

    return run_transactional(client, _set)


def _query(field: str, value: str, limit: int, firestore_client: Any | None) -> list[tuple[str, dict]]:
    query = _grants(_client(firestore_client)).where(filter=FieldFilter(field, '==', value)).limit(limit)
    return [(snapshot.id, snapshot.to_dict() or {}) for snapshot in query.stream()]


def grants_for_order(order_id: str, *, limit: int = 100, firestore_client: Any | None = None) -> list[tuple[str, dict]]:
    return _query('order_id', order_id, limit, firestore_client)


def grants_for_email_hash(
    email_hash: str, *, limit: int = 5, firestore_client: Any | None = None
) -> list[tuple[str, dict]]:
    return _query('email_hash', email_hash, limit, firestore_client)


def grant_for_token_hash(token_hash: str, *, firestore_client: Any | None = None) -> Optional[tuple[str, dict]]:
    rows = _query('claim_token_hash', token_hash, 1, firestore_client)
    return rows[0] if rows else None


def claim_auto_check_slot(uid: str, *, seconds: int = AUTO_CHECK_SECONDS) -> bool:
    """At most one automatic grant lookup per user per window: one Redis SET NX EX per basic user's
    subscription read. Redis errors skip the lookup (fail closed), so an outage never turns into a
    Firebase Auth and Firestore lookup on every subscription read; the link and code still claim."""
    try:
        return bool(
            redis_db.request_deadline_redis_client().set(f'shopify_grant_auto_check:{uid}', '1', ex=seconds, nx=True)
        )
    except Exception as error:
        logger.warning('shopify grant auto-check throttle unavailable uid=%s: %s', uid, type(error).__name__)
        return False


def claim_grant(
    grant_id: str,
    uid: str,
    *,
    method: str,
    trial: Optional[dict] = None,
    now: Optional[datetime] = None,
    firestore_client: Any | None = None,
) -> tuple[str, Optional[int]]:
    """Claim ``grant_id`` for ``uid`` and write the owner's ``subscription_promo`` atomically.

    Returns ``(outcome, ends_at)``. ``ends_at`` is set for ``claimed`` and ``already_mine``.
    """
    client = _client(firestore_client)
    clock = now or datetime.now(timezone.utc)
    grant_ref = _grants(client).document(grant_id)
    user_ref = client.collection('users').document(uid)

    @transactional
    def _claim(transaction) -> tuple[str, Optional[int]]:
        grant_snapshot = grant_ref.get(transaction=transaction)
        protect_credit = pro_referral.enabled(uid)
        fields = [*USER_FIELDS, pro_referral.CREDIT] if protect_credit else USER_FIELDS
        user_snapshot = user_ref.get(transaction=transaction, field_paths=fields)
        grant = grant_snapshot.to_dict() if grant_snapshot.exists else None
        if not grant or grant.get('shadow'):
            return MISSING, None
        status = grant.get('status')
        if status == grant_config.STATUS_REVOKED:
            return REVOKED, None
        if status == grant_config.STATUS_CLAIMED:
            if grant.get('claimed_by_uid') == uid:
                return ALREADY_MINE, _epoch(grant.get('ends_at'))
            return ALREADY_CLAIMED, None
        if status != grant_config.STATUS_UNCLAIMED:
            return MISSING, None
        user = (user_snapshot.to_dict() or {}) if user_snapshot.exists else {}
        stored = user.get('subscription') or {}
        if trial:
            # Stripe trials project to active. Only exempt this exact row, never a replacement or a promo.
            if (
                user.get('stripe_customer_id') != trial['customer']
                or stored.get('provider')
                or stored.get('prepaid')
                or stored.get('stripe_subscription_id') not in (None, trial['id'])
                or trial['trial_end'] <= clock.timestamp()
            ):
                return HAS_PLAN, None
            if (
                stored.get('stripe_subscription_id') == trial['id']
                and stored.get('current_period_end') == trial['trial_end']
            ):
                stored = {}
        # A purchased month takes precedence over referral access, including
        # when Stripe or Play restored the referral as the subscription floor.
        bank = pro_referral.bank_promo(user, int(clock.timestamp())) if protect_credit else {}
        if bank and trial:
            # A referral must never admit a previously blocked trial-overlap mutation.
            return HAS_PLAN, None
        if bank and pro_referral.restored_promo(stored, user[PROMO_FIELD]):
            stored = {}
        if grant_config.has_live_paid_plan(stored, None if bank else user.get(PROMO_FIELD), clock):
            return HAS_PLAN, None
        days = int(grant.get('days') or 0)
        plan = grant.get('plan') or grant_config.PLAN
        if days <= 0:
            return MISSING, None
        ends_at = clock + timedelta(days=days)
        transaction.update(
            grant_ref,
            {
                'status': grant_config.STATUS_CLAIMED,
                'claimed_by_uid': uid,
                'claimed_at': clock,
                'claim_method': method,
                **({'overlapping_trial': trial} if trial else {}),
                'ends_at': ends_at,
            },
        )
        promo = {
            'plan': plan,
            'status': 'active',
            'granted_at': clock,
            'expires_at': ends_at,
            'source': grant_config.SOURCE,
            'shopify_grant_id': grant_id,
            'shopify_order_id': grant.get('order_id'),
        }
        if user_snapshot.exists:
            transaction.update(user_ref, {**bank, PROMO_FIELD: promo})
        else:
            transaction.set(user_ref, {PROMO_FIELD: promo}, merge=True)
        go_paid_release.owe(transaction, client, uid)
        return CLAIMED, int(ends_at.timestamp())

    with writing('subscription_cache', uid):
        return run_transactional(client, _claim)


def revoke_grant(
    grant_id: str,
    *,
    refund_id: Optional[str] = None,
    now: Optional[datetime] = None,
    firestore_client: Any | None = None,
) -> tuple[Optional[str], Optional[str]]:
    """Revoke one grant. Returns ``(previous status, uid whose promo was revoked)``.

    ``refund_id`` is recorded so a redelivered partial refund counts the grants it already revoked.

    The owner's ``subscription_promo`` is revoked only when it is this grant's, so a paid plan or
    another promotion on the same account is never touched.
    """
    client = _client(firestore_client)
    clock = now or datetime.now(timezone.utc)
    grant_ref = _grants(client).document(grant_id)
    known = get_grant(grant_id, firestore_client=client) or {}
    expected_uid = known.get('claimed_by_uid')

    @transactional
    def _revoke(transaction) -> tuple[Optional[str], Optional[str]]:
        grant_snapshot = grant_ref.get(transaction=transaction)
        grant = grant_snapshot.to_dict() if grant_snapshot.exists else None
        if not grant:
            return None, None
        status = grant.get('status')
        owner = grant.get('claimed_by_uid') if status == grant_config.STATUS_CLAIMED else None
        user_ref = client.collection('users').document(owner) if owner else None
        user_snapshot = user_ref.get(transaction=transaction, field_paths=USER_FIELDS) if user_ref else None
        if status == grant_config.STATUS_REVOKED:
            return status, None
        transaction.update(
            grant_ref, {'status': grant_config.STATUS_REVOKED, 'revoked_at': clock, 'revoked_by_refund': refund_id}
        )
        if user_ref is None or user_snapshot is None or not user_snapshot.exists:
            return status, None
        promo = (user_snapshot.to_dict() or {}).get(PROMO_FIELD)
        if not isinstance(promo, dict) or promo.get('shopify_grant_id') != grant_id:
            return status, None
        transaction.update(user_ref, {f'{PROMO_FIELD}.status': 'revoked', f'{PROMO_FIELD}.revoked_at': clock})
        return status, owner

    if expected_uid:
        with writing('subscription_cache', expected_uid):
            previous, revoked_uid = run_transactional(client, _revoke)
    else:
        previous, revoked_uid = run_transactional(client, _revoke)
    if revoked_uid and revoked_uid != expected_uid:
        # Claimed between the pre-read and the transaction: fence that owner's cache too.
        with writing('subscription_cache', revoked_uid):
            pass
    return previous, revoked_uid
