"""Verify the paid owner and mailbox before offering Stripe plan recovery."""

import os
import hmac
import time

import httpx
import stripe
from firebase_admin import auth

from database import billing_recovery_owners as records
from database import play_subscriptions
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.users import get_existing_user_subscription
from utils.subscription import is_paid_plan
from utils import play_billing

MAX_AUTH_AGE_SECONDS = 5 * 60


def link_offer_key(keys: records.RecoveryKeys, owner: dict, destination_uid: str, *, window: int | None = None) -> str:
    purchase = owner.get('purchase_key') or owner['subscription_id']
    version = owner.get('expires_at') or owner['revision']
    window = int(time.time()) // MAX_AUTH_AGE_SECONDS if window is None else window
    return keys.digest('link_offer', f"{purchase}\0{owner['uid']}\0{destination_uid}\0{version}\0{window}")


def valid_offer_key(keys: records.RecoveryKeys, owner: dict, uid: str, offer: str) -> bool:
    window = int(time.time()) // MAX_AUTH_AGE_SECONDS
    return offer.isascii() and any(
        hmac.compare_digest(link_offer_key(keys, owner, uid, window=value), offer) for value in (window, window - 1)
    )


def verified_identity(token: str, uid: str | None = None, *, independent_proof: bool = False) -> tuple[str, str]:
    try:
        claims = auth.verify_id_token(token, check_revoked=True)
        token_uid = claims['uid']
        user = auth.get_user(token_uid)
    except Exception:
        raise records.RecoveryRefused from None
    email = claims.get('email')
    if (
        (uid is not None and uid != token_uid)
        or user.disabled
        or claims.get('email_verified') is not True
        or not user.email_verified
        or not email
        or not user.email
        or email.strip().lower() != user.email.strip().lower()
    ):
        raise records.RecoveryRefused
    if independent_proof:
        auth_age = int(time.time()) - claims.get('auth_time', 0)
        firebase = claims.get('firebase') or {}
        provider = firebase.get('sign_in_provider')
        linked = {identity.provider_id for identity in user.provider_data}
        if not 0 <= auth_age <= MAX_AUTH_AGE_SECONDS or not (
            (provider in {'google.com', 'apple.com'} and provider in linked) or firebase.get('sign_in_second_factor')
        ):
            raise records.RecoveryRefused
    return token_uid, email


def live_subscription(subscription_id: str):
    snapshot = stripe.Subscription.retrieve(subscription_id, expand=['latest_invoice.charge'])
    metadata = snapshot.get('metadata') or {}
    invoice = snapshot.get('latest_invoice')
    charge = invoice.get('charge') if hasattr(invoice, 'get') else None
    if (
        snapshot.get('status') != 'active'
        or (snapshot.get('current_period_end') or 0) <= int(time.time())
        or metadata.get('app_id')
        or not hasattr(invoice, 'get')
        or invoice.get('status') != 'paid'
        or (invoice.get('amount_paid', 0) > 0 and not hasattr(charge, 'get'))
        or (hasattr(charge, 'get') and (charge.get('refunded') or charge.get('amount_refunded')))
    ):
        raise records.RecoveryRefused
    return snapshot


def begin_enrollment(keys: records.RecoveryKeys, uid: str, email: str) -> None:
    subscription = get_existing_user_subscription(uid)
    if (
        subscription is None
        or not is_paid_plan(subscription.plan)
        or subscription.provider == 'play'
        or not subscription.stripe_subscription_id
        or not subscription.stripe_subscription_id.startswith('sub_')
        or account_deletion_blocks_user_work(uid, fresh=True)
    ):
        raise records.RecoveryRefused
    subscription_id = subscription.stripe_subscription_id
    live = live_subscription(subscription_id)
    owner = records.stripe_owner(keys, subscription_id)
    if not owner:
        # A bounded enrollment can recover a legacy binding. A current Omi
        # projection and the provider's server-owned uid must independently agree.
        if (live.get('metadata') or {}).get('uid') != uid:
            raise records.RecoveryRefused
        owner = records.record_stripe_owner(keys, subscription_id, uid)
    if owner.get('uid') != uid:
        raise records.RecoveryRefused
    api_key = os.environ.get('RESEND_API_KEY')
    sender = os.environ.get('SHARE_EMAIL_FROM_ADDRESS', 'notes@mail.omi.me')
    if not api_key:
        raise RuntimeError('Transactional email is unavailable')
    challenge = records.start_email_proof(keys, owner, keys.email_digest(email))
    with httpx.Client(timeout=5.0, follow_redirects=False) as email_client:
        response = email_client.post(
            'https://api.resend.com/emails',
            headers={'Authorization': f'Bearer {api_key}'},
            json={
                'from': f'Omi <{sender}>',
                'to': [email],
                'subject': 'Verify your Omi plan recovery email',
                'text': f'Enter this code in Omi to verify plan recovery. It expires in 10 minutes.\n\n{challenge}',
            },
        )
    if not response.is_success:
        raise RuntimeError('Transactional email delivery failed')


def recoverable_owner(keys: records.RecoveryKeys, uid: str, email: str) -> dict | None:
    current = get_existing_user_subscription(uid)
    if current is not None and is_paid_plan(current.plan):
        return None
    digest = keys.email_digest(email)
    owner = records.find_email_owner(digest)
    if not owner or owner.get('uid') == uid:
        return None
    try:
        source_uid = owner['uid']
        source = auth.get_user(source_uid)
        if (
            source.disabled
            or not source.email_verified
            or not source.email
            or keys.email_digest(source.email) != digest
            or account_deletion_blocks_user_work(source_uid, fresh=True)
        ):
            return None
        live_subscription(owner['subscription_id'])
    except (records.RecoveryRefused, auth.UserNotFoundError):
        return None
    return owner


def recoverable_play(keys: records.RecoveryKeys, uid: str):
    offer = records.play_restore_offer(keys, uid)
    if not offer or offer.get('uid') == uid:
        return None
    purchase = play_subscriptions.get_purchase(offer['purchase_key']) or {}
    token = purchase.get('purchase_token')
    if (
        not token
        or play_subscriptions.token_key(token) != offer['purchase_key']
        or purchase.get('uid') != offer['uid']
        or play_billing.refunded_through(purchase) is not None
        or play_subscriptions.get_user_pointer(offer['uid']) != offer['purchase_key']
        or account_deletion_blocks_user_work(offer['uid'], fresh=True)
    ):
        return None
    try:
        state = play_billing._fetch(play_billing.get_publisher(), token)
        play_billing._check_product(state)
    except play_billing.PlayBillingError:
        return None
    if state.has_access(int(time.time())) and state.state in play_billing.PAID_STATES and state.acknowledged:
        return {**offer, 'purchase_updated_at': purchase.get('updated_at')}, play_billing.play_subscription(state)
    return None
