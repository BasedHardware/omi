"""Server-owned purchase and email proof records for billing recovery."""

import hashlib
import hmac
import logging
import os
import secrets
import time
from dataclasses import dataclass
from threading import Lock

from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database._client import get_data_plane_firestore_client, run_transactional
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.firestore_tier_context import invalidate_subscription
from database.fsr_read_cache import writing
from config.plan_catalog import PAID_PLAN_IDS
from database import play_subscriptions

OWNER_COLLECTION = 'billing_recovery_owners'
CHECKOUT_COLLECTION = 'billing_recovery_checkouts'
CHALLENGE_COLLECTION = 'billing_recovery_challenges'
PROOF_TTL_SECONDS = 90 * 86400
CHALLENGE_TTL_SECONDS = 10 * 60
logger = logging.getLogger(__name__)
_configuration_warning_lock = Lock()
_configuration_warning_emitted = False


class RecoveryRefused(Exception):
    """The request cannot prove that it is eligible for billing recovery."""


@dataclass(frozen=True)
class RecoveryKeys:
    namespace: str
    secret: bytes

    def digest(self, purpose: str, value: str) -> str:
        payload = f'v1\0{self.namespace}\0{purpose}\0{value}'.encode()
        return 'v1-' + hmac.new(self.secret, payload, hashlib.sha256).hexdigest()

    def email_digest(self, email: str) -> str:
        return self.digest('email', email.strip().lower())


def _warn_misconfigured_keys() -> None:
    global _configuration_warning_emitted
    with _configuration_warning_lock:
        if _configuration_warning_emitted:
            return
        _configuration_warning_emitted = True
    logger.warning('Billing recovery key configuration is incomplete or invalid; recovery is disabled')


def configured_keys() -> RecoveryKeys | None:
    secret = os.getenv('BILLING_RECOVERY_KEY')
    namespace = os.getenv('BILLING_RECOVERY_NAMESPACE')
    if not secret and not namespace:
        return None
    if not secret or not namespace or len(secret.encode()) < 32 or not namespace.strip():
        _warn_misconfigured_keys()
        return None
    return RecoveryKeys(namespace.strip(), secret.encode())


def purge_account_records(uid: str) -> int:
    """Delete recovery records that refer to this account; propagate failures so wipes can retry."""
    client = get_data_plane_firestore_client()
    deleted = 0
    collections = (
        (OWNER_COLLECTION, ('uid',)),
        (CHECKOUT_COLLECTION, ('uid',)),
        (CHALLENGE_COLLECTION, ('uid', 'source_uid', 'destination_uid')),
    )
    for collection_name, owner_fields in collections:
        for field in owner_fields:
            while True:
                snapshots = list(
                    client.collection(collection_name)
                    .where(filter=FieldFilter(field, '==', uid))
                    .limit(450)
                    .stream()
                )
                if not snapshots:
                    break
                batch = client.batch()
                for snapshot in snapshots:
                    batch.delete(snapshot.reference)
                batch.commit()
                deleted += len(snapshots)
                if len(snapshots) < 450:
                    break
    return deleted


def accepting_links() -> bool:
    return os.getenv('BILLING_RECOVERY_ACCEPT_LINKS', '').lower() == 'true'


def _data(document, transaction=None, *, fields=None) -> dict:
    return document.get(field_paths=fields, transaction=transaction).to_dict() or {}


def _allows_work(document, transaction) -> bool:
    snapshot = document.get(field_paths=['wipe_status'], transaction=transaction)
    return not account_deletion_marker_blocks_access(
        marker_exists=snapshot.exists, raw_status=(snapshot.to_dict() or {}).get('wipe_status')
    )


def record_checkout(keys: RecoveryKeys, session_id: str, uid: str) -> None:
    client = get_data_plane_firestore_client()
    record = client.collection(CHECKOUT_COLLECTION).document(keys.digest('stripe_checkout', session_id))
    try:
        record.create({'uid': uid})
    except AlreadyExists:
        if _data(record).get('uid') != uid:
            raise RecoveryRefused from None


def checkout_owner(keys: RecoveryKeys, session_id: str) -> str | None:
    client = get_data_plane_firestore_client()
    record = client.collection(CHECKOUT_COLLECTION).document(keys.digest('stripe_checkout', session_id))
    return _data(record).get('uid')


def stripe_owner(keys: RecoveryKeys, subscription_id: str) -> dict:
    client = get_data_plane_firestore_client()
    doc = client.collection(OWNER_COLLECTION).document(keys.digest('stripe_subscription', subscription_id))
    return _data(doc)


def stripe_owner_matches(uid: str, subscription_id: str | None) -> bool:
    keys = configured_keys()
    if keys is None or not subscription_id:
        return True
    owner = stripe_owner(keys, subscription_id)
    return not owner or owner.get('uid') == uid


def record_stripe_owner(keys: RecoveryKeys, subscription_id: str, uid: str) -> dict:
    client = get_data_plane_firestore_client()
    doc = client.collection(OWNER_COLLECTION).document(keys.digest('stripe_subscription', subscription_id))
    deletion = account_deletion_document(uid, firestore_client=client)
    owner = {'uid': uid, 'revision': 1, 'provider': 'stripe', 'subscription_id': subscription_id}

    @firestore.transactional
    def apply(transaction):
        current = _data(doc, transaction)
        if current:
            return current
        if not _allows_work(deletion, transaction):
            raise RecoveryRefused
        transaction.create(doc, owner)
        return owner

    return run_transactional(client, apply, transient=True)


def start_email_proof(keys: RecoveryKeys, owner: dict, email_digest: str) -> str:
    challenge = secrets.token_urlsafe(32)
    client = get_data_plane_firestore_client()
    doc = client.collection(CHALLENGE_COLLECTION).document(keys.digest('enrollment', challenge))
    doc.create(
        {
            'uid': owner['uid'],
            'owner_revision': owner['revision'],
            'subscription_id': owner['subscription_id'],
            'email_digest': email_digest,
            'expires_at': int(time.time()) + CHALLENGE_TTL_SECONDS,
            'consumed': False,
        }
    )
    return challenge


def finish_email_proof(keys: RecoveryKeys, challenge: str, uid: str, email_digest: str) -> None:
    client = get_data_plane_firestore_client()
    proof_ref = client.collection(CHALLENGE_COLLECTION).document(keys.digest('enrollment', challenge))
    deletion = account_deletion_document(uid, firestore_client=client)
    user_ref = client.collection('users').document(uid)
    now = int(time.time())

    @firestore.transactional
    def apply(transaction):
        proof = _data(proof_ref, transaction)
        if (
            proof.get('uid') != uid
            or proof.get('email_digest') != email_digest
            or proof.get('consumed') is not False
            or proof.get('expires_at', 0) <= now
        ):
            raise RecoveryRefused
        subscription_id = proof['subscription_id']
        owner_ref = client.collection(OWNER_COLLECTION).document(keys.digest('stripe_subscription', subscription_id))
        owner = _data(owner_ref, transaction)
        subscription = _data(user_ref, transaction, fields=['subscription']).get('subscription') or {}
        if (
            owner.get('uid') != uid
            or owner.get('revision') != proof['owner_revision']
            or subscription.get('stripe_subscription_id') != subscription_id
            or subscription.get('provider') == 'play'
            or not _allows_work(deletion, transaction)
        ):
            raise RecoveryRefused
        transaction.update(proof_ref, {'consumed': True})
        transaction.update(
            owner_ref,
            {'verified_email_digest': email_digest, 'email_proved_at': now, 'email_proof_version': 1},
        )

    run_transactional(client, apply, transient=True)


def find_email_owner(email_digest: str, *, firestore_client=None) -> dict | None:
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    matches = (
        client.collection(OWNER_COLLECTION)
        .where(filter=FieldFilter('verified_email_digest', '==', email_digest))
        .limit(2)
    )
    records = [snapshot.to_dict() or {} for snapshot in matches.stream()]
    if len(records) != 1:
        return None
    record = records[0]
    if record.get('email_proof_version') != 1 or record.get('email_proved_at', 0) <= time.time() - PROOF_TTL_SECONDS:
        return None
    return record


def require_purchase_owner(client, transaction, uid: str, subscription: dict, play_purchase: str | None = None) -> None:
    if play_purchase is not None:
        ref = client.collection(play_subscriptions.COLLECTION).document(play_purchase)
        if _data(ref, transaction, fields=['uid']).get('uid') != uid:
            raise RecoveryRefused
        return
    subscription_id = subscription.get('stripe_subscription_id')
    if not isinstance(subscription_id, str) or not subscription_id.startswith('sub_'):
        return
    keys = configured_keys()
    if keys is None:
        return
    ref = client.collection(OWNER_COLLECTION).document(keys.digest('stripe_subscription', subscription_id))
    row = _data(ref, transaction)
    if row and row.get('uid') != uid:
        raise RecoveryRefused


def offer_play_restore(keys: RecoveryKeys, destination_uid: str, purchase_key: str, owner_uid: str) -> None:
    client = get_data_plane_firestore_client()
    ref = client.collection(CHALLENGE_COLLECTION).document(keys.digest('play_restore', destination_uid))
    ref.set({
        'purchase_key': purchase_key,
        'uid': owner_uid,
        'source_uid': owner_uid,
        'destination_uid': destination_uid,
        'expires_at': int(time.time()) + CHALLENGE_TTL_SECONDS,
    })


def play_restore_offer(keys: RecoveryKeys, destination_uid: str) -> dict | None:
    client = get_data_plane_firestore_client()
    ref = client.collection(CHALLENGE_COLLECTION).document(keys.digest('play_restore', destination_uid))
    offer = _data(ref)
    if offer.get('expires_at', 0) <= time.time() or offer.get('consumed'):
        return None
    return offer


def transfer(
    keys: RecoveryKeys, owner: dict, destination_uid: str, email_digest: str | None, paid: dict, basic: dict
) -> None:
    """Consume one consent for this owner revision while moving both projections."""
    source_uid = owner['uid']
    play_purchase = paid.get('provider') == 'play'
    purchase = owner['purchase_key'] if play_purchase else owner['subscription_id']
    if source_uid == destination_uid or (not play_purchase and paid.get('stripe_subscription_id') != purchase):
        raise RecoveryRefused
    client = get_data_plane_firestore_client()
    owner_ref = (
        client.collection(play_subscriptions.COLLECTION).document(purchase)
        if play_purchase
        else client.collection(OWNER_COLLECTION).document(keys.digest('stripe_subscription', purchase))
    )
    source_ref = client.collection('users').document(source_uid)
    dest_ref = client.collection('users').document(destination_uid)
    source_deletion = account_deletion_document(source_uid, firestore_client=client)
    dest_deletion = account_deletion_document(destination_uid, firestore_client=client)
    claim_key = (
        keys.digest('play_restore', destination_uid)
        if play_purchase
        else keys.digest('transfer_consent', f"{purchase}\0{owner['revision']}\0{source_uid}\0{destination_uid}")
    )
    claim_ref = client.collection(CHALLENGE_COLLECTION).document(claim_key)
    now = int(time.time())

    @firestore.transactional
    def apply(transaction):
        current = _data(owner_ref, transaction)
        source_fields = ['subscription', play_subscriptions.USER_POINTER_FIELD]
        if not play_purchase:
            source_fields.append('stripe_renewal_state')
        source = _data(source_ref, transaction, fields=source_fields)
        dest_snapshot = dest_ref.get(
            field_paths=['subscription', play_subscriptions.USER_POINTER_FIELD, play_subscriptions.PENDING_FIELD],
            transaction=transaction,
        )
        dest = dest_snapshot.to_dict() or {}
        consumed = _data(claim_ref, transaction)
        source_sub = source.get('subscription') or {}
        dest_sub = dest.get('subscription') or {}
        if play_purchase:
            eligible = (
                not consumed.get('consumed')
                and consumed.get('purchase_key') == purchase
                and consumed.get('uid') == source_uid
                and consumed.get('expires_at', 0) > now
                and source.get(play_subscriptions.USER_POINTER_FIELD) == purchase
                and source_sub.get('provider') == 'play'
                and not current.get('revoked_through')
                and not current.get('revoked')
                and current.get('updated_at') == owner.get('purchase_updated_at')
            )
        else:
            eligible = (
                not consumed
                and current.get('revision') == owner['revision']
                and current.get('verified_email_digest') == email_digest
                and current.get('email_proved_at', 0) > now - PROOF_TTL_SECONDS
                and source_sub.get('stripe_subscription_id') == purchase
            )
        if (
            not eligible
            or current.get('uid') != source_uid
            or source_sub.get('plan') not in PAID_PLAN_IDS
            or not dest_snapshot.exists
            or dest_sub.get('plan') in PAID_PLAN_IDS
            or dest_sub.get('stripe_subscription_id')
            or dest.get('play_current_purchase')
            or dest.get('play_pending_purchase')
            or not _allows_work(source_deletion, transaction)
            or not _allows_work(dest_deletion, transaction)
        ):
            raise RecoveryRefused
        if play_purchase:
            transaction.update(claim_ref, {'consumed': True})
            transaction.update(
                owner_ref,
                {
                    'uid': destination_uid,
                    'original_account': current.get('original_account') or current.get('obfuscated_account_id'),
                },
            )
            transaction.update(source_ref, {'subscription': basic, play_subscriptions.USER_POINTER_FIELD: None})
            transaction.update(
                dest_ref,
                {
                    'subscription': paid,
                    play_subscriptions.USER_POINTER_FIELD: purchase,
                    play_subscriptions.CUSTOMER_FIELD: True,
                    play_subscriptions.BOUND_FIELD: True,
                },
            )
        else:
            transaction.create(
                claim_ref,
                {
                    'consumed': True,
                    'source_uid': source_uid,
                    'destination_uid': destination_uid,
                    'expires_at': now + CHALLENGE_TTL_SECONDS,
                },
            )
            transaction.set(
                owner_ref,
                {
                    'uid': destination_uid,
                    'revision': owner['revision'] + 1,
                    'subscription_id': purchase,
                    'provider': 'stripe',
                },
            )
            source_patch = {'subscription': basic, 'billing_transfer_out': True}
            destination_patch = {'subscription': paid, 'billing_transfer_in': purchase}
            renewal_state = source.get('stripe_renewal_state') or {}
            if renewal_state.get('subscription_id') == purchase:
                source_patch['stripe_renewal_state'] = {}
                destination_patch['stripe_renewal_state'] = renewal_state
            transaction.update(source_ref, source_patch)
            transaction.update(dest_ref, destination_patch)

    with writing('subscription_cache', source_uid), writing('subscription_cache', destination_uid):
        invalidate_subscription(source_uid)
        invalidate_subscription(destination_uid)
        try:
            run_transactional(client, apply, transient=True)
        finally:
            invalidate_subscription(source_uid)
            invalidate_subscription(destination_uid)
