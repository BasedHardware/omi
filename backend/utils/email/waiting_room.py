"""One 24h Waiting Room follow-up. No rule, stale rule or uncertain eligibility means no mail."""

from datetime import datetime, timezone
from html import escape
import logging
import os
import re
from typing import Any

from firebase_admin import auth
from google.cloud.firestore_v1 import FieldFilter
import httpx

from database import waiting_room
from database._client import get_firestore_client
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils import experiments, mass_sends, omi_flags
from utils.flag_experiments import Facts
from utils.email import lifecycle

logger = logging.getLogger(__name__)
FLAG = 'waiting-room-email-24h'
CAMPAIGN = 'waiting_room_email_24h'
TREATMENT_SHARE = 0.8
STORE = (
    'https://www.omi.me/?_ref=waiting_room_email_24h&utm_source=omi_app'
    '&utm_medium=email&utm_campaign=waiting_room_email_24h'
)
SUBJECT = 'Still thinking about Omi?'
BODY = 'Wear Omi during a conversation, then open the app to see a summary and your action items.'
FOOTER = 'You received this email because you signed up for Omi and opted in to marketing emails.'


def message(unsubscribe: str) -> dict[str, str]:
    return {
        'subject': SUBJECT,
        'text': f'{BODY}\n\nExplore Omi: {STORE}\n\n{FOOTER}\nUnsubscribe: {unsubscribe}',
        'html': (
            f'<p>{BODY}</p><p><a href="{escape(STORE)}">Explore Omi</a></p>'
            f'<p>{FOOTER}<br><a href="{escape(unsubscribe)}">Unsubscribe</a></p>'
        ),
    }


def enabled(uid: str | None = None) -> bool:
    rule = omi_flags.snapshot().rules.get(FLAG)
    if not rule or not rule.active or rule.variant or 'backend' not in rule.surfaces:
        return False
    if omi_flags.snapshot_age_seconds() > omi_flags.STORE_POLL_SECONDS:
        return False
    return omi_flags.evaluate(rule, uid).enabled if uid is not None else True


def arm(uid: str) -> str:
    # Independent of the flag rollout, so a staged launch cannot select only one arm.
    return experiments.assigned_variant(CAMPAIGN, uid, treatment_share=TREATMENT_SHARE)


def _subscribed(email: str) -> bool:
    response = httpx.get(
        'https://a.klaviyo.com/api/profiles/',
        headers={'Authorization': f'Klaviyo-API-Key {os.environ["KLAVIYO_PRIVATE_API_KEY"]}', 'revision': '2026-10-15'},
        params={'filter': f'equals(email,"{email}")', 'additional-fields[profile]': 'subscriptions'},
        timeout=5,
    )
    response.raise_for_status()
    profiles = response.json()['data']
    if len(profiles) != 1:
        return False
    profile = profiles[0]
    attributes = profile['attributes']
    marketing = attributes['subscriptions']['email']['marketing']
    return (
        attributes['email'].strip().lower() == email
        and marketing['consent'] == 'SUBSCRIBED'
        and marketing['can_receive_email_marketing'] is True
        and not marketing.get('suppression')
        and not marketing.get('list_suppressions')
    )


def _confirmed_nonbuyer(email: str) -> bool:
    # The prepaid webhook only sees qualifying bundles. A normal orders token
    # also hides historical orders, so require all-order access on this response.
    response = httpx.post(
        'https://omidotme.myshopify.com/admin/api/2026-10/graphql.json',
        headers={'X-Shopify-Access-Token': os.environ['SHOPIFY_ADMIN_ACCESS_TOKEN']},
        json={
            'query': '''query WaitingRoomBuyer($query: String!) {
                currentAppInstallation { accessScopes { handle } }
                orders(first: 1, query: $query) { nodes { id } }
            }''',
            'variables': {'query': f'email:"{email}"'},
        },
        timeout=5,
    )
    response.raise_for_status()
    result = response.json()
    if result.get('errors') or any(item.get('warnings') for item in result.get('extensions', {}).get('search', [])):
        return False
    data = result['data']
    scopes = {scope['handle'] for scope in data['currentAppInstallation']['accessScopes']}
    return 'read_all_orders' in scopes and data['orders']['nodes'] == []


def _suppression(user: dict) -> str | None:
    if not user or (user.get('email_preferences') or {}).get('lifecycle_opted_out'):
        return 'opted_out'
    if user.get('waiting_room_owner'):
        return 'owner'
    onboarding = user.get('onboarding') or {}
    if onboarding.get('completed') or onboarding.get('device_onboarding_completed'):
        return 'onboarded'
    if any(
        user.get(field)
        for field in ('has_paired_device', 'first_device_paired_at', 'paired_pendants', 'first_pairing_seen_at')
    ):
        return 'paired'
    return None


def dispatch(uid: str, now: datetime, *, firestore_client: Any) -> str:
    if not enabled(uid):
        return 'disabled'
    user = waiting_room.take_due(uid, now, firestore_client=firestore_client)
    if not user:
        return 'not_due'
    reason = _suppression(user)
    if reason:
        return reason
    account = auth.get_user(uid)
    created = datetime.fromtimestamp(account.user_metadata.creation_timestamp / 1000, tz=timezone.utc)
    if not created <= user['waiting_room_entered_at'] < created + waiting_room.DELAY:
        return 'not_new'
    email = (account.email or '').strip().lower()
    if account.disabled or not account.email_verified or not re.fullmatch(r'[a-z0-9._+%-]+@[a-z0-9.-]+', email):
        return 'unverified'
    if Facts(uid, user, now).owner:
        return 'paired'
    if not _subscribed(email):
        return 'no_consent'
    if not _confirmed_nonbuyer(email):
        return 'buyer_or_unknown'

    # Recheck local signals after both lookups, before recording either arm.
    current = firestore_client.collection('users').document(uid).get().to_dict()
    reason = _suppression(current)
    if reason:
        return reason
    if account_deletion_blocks_user_work(uid, firestore_client=firestore_client, fresh=True):
        return 'deleting'
    if not enabled(uid):
        return 'disabled'
    assignment = experiments.enroll(
        experiment_id=CAMPAIGN,
        uid=uid,
        treatment_share=TREATMENT_SHARE,
        source='waiting_room',
        firestore_client=firestore_client,
    )
    if not assignment or not assignment.newly_enrolled:
        return 'not_enrolled'
    if not assignment.is_treatment:
        return 'holdout'
    content = message(lifecycle.unsubscribe_url(uid))
    # Consent can change during Shopify lookup and enrollment. Provider errors
    # abort this consumed opportunity in the job's per-account error handler.
    if not _subscribed(email):
        return 'no_consent'
    if not lifecycle.claim_lifecycle_send(uid, CAMPAIGN, firestore_client=firestore_client):
        return 'unclaimed'
    lifecycle.send_lifecycle_email(
        uid=uid, campaign=CAMPAIGN, to_email=email, firestore_client=firestore_client, **content
    )
    return 'sent'


def due_accounts(now: datetime, *, firestore_client: Any = None) -> list[str]:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = (
        client.collection('users')
        .where(filter=FieldFilter('waiting_room_due_at', '>', now - waiting_room.WINDOW))
        .where(filter=FieldFilter('waiting_room_due_at', '<=', now))
        .select([])
        .limit(100)
    )
    return [doc.id for doc in query.stream()]


def run_waiting_room_email() -> None:
    try:
        if not enabled():
            return
        client = get_firestore_client()
        uids = due_accounts(datetime.now(timezone.utc), firestore_client=client)
    except Exception as exc:
        logger.warning('waiting_room_email selection closed error=%s', type(exc).__name__)
        return
    if not uids:
        return
    skip = mass_sends.skips()
    for uid in uids:
        try:
            outcome = (
                'mass_send_skipped' if skip(uid) else dispatch(uid, datetime.now(timezone.utc), firestore_client=client)
            )
        except lifecycle.LifecycleEmailSuppressed:
            outcome = 'opted_out'
        except Exception as exc:
            # Provider exceptions can contain an address or a complete request URL.
            outcome = f'closed_{type(exc).__name__}'
        logger.info('waiting_room_email uid=%s arm=%s outcome=%s', uid, arm(uid), outcome)
