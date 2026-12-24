"""Shared app and web referral service. Keep the original ref1 signature domain."""

import base64
import hashlib
import hmac
import logging
import os
import re
from typing import TYPE_CHECKING

import firebase_admin.auth

from config import pro_referral as program
from database import referrals
from database.conversation_effect_fence import ConversationEffectSource
from utils.observability.fallback import record_fallback
from utils.product_telemetry import emit_product_event

if TYPE_CHECKING:
    from models.conversation import Conversation

logger = logging.getLogger(__name__)


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def signed_code(uid: str) -> str:
    secret = os.getenv('ENCRYPTION_SECRET', '')
    if len(secret) < 32 or not program.UID.fullmatch(uid):
        raise ValueError('Referral signing unavailable')
    payload = 'ref1.' + _encode(uid.encode())
    signature = hmac.new(secret.encode(), f'omi-desktop-referral:{payload}'.encode(), hashlib.sha256)
    return f'{payload}.{_encode(signature.digest())}'


def resolve(code: str) -> str | None:
    match = re.fullmatch(r'ref1\.([A-Za-z0-9_-]{2,171})\.[A-Za-z0-9_-]{43}', code)
    if match:
        try:
            uid = base64.urlsafe_b64decode(match[1] + '==').decode('ascii')
            if hmac.compare_digest(code, signed_code(uid)) and program.enabled(uid):
                return uid
        except ValueError:
            return None
    return None


def track(uid: str, event: str, **properties: str | int) -> None:
    emit_product_event(uid=uid, event=event, properties={'program': program.PROGRAM, **properties})


def verified(account: firebase_admin.auth.UserRecord) -> bool:
    return bool(not account.disabled and account.provider_data and (account.email_verified or account.phone_number))


def _verified_inviter(uid: str) -> bool:
    try:
        return verified(firebase_admin.auth.get_user(uid))
    except firebase_admin.auth.UserNotFoundError:
        return False


def apply(
    uid: str,
    *,
    inviter: str | None = None,
    completed_speech: ConversationEffectSource | None = None,
    settled_stripe_id: str | None = None,
) -> bool:
    if not program.enabled(uid):
        return False
    # With exactly two members the other account can be checked before the
    # transaction. Bind the claim to that pair so a rotated QA pair cannot earn it.
    other = next(iter(program.qa_pair() - {uid}))
    if inviter and inviter != other:
        return False
    eligible = (inviter is not None or completed_speech is not None) and _verified_inviter(other)
    if inviter and not eligible:
        return False
    events = referrals.apply_referral(
        uid,
        inviter=inviter,
        completed_speech=completed_speech,
        verified_partner=other if eligible else None,
        settled_stripe_id=settled_stripe_id,
    )
    for member, role in events:
        if role == 'claimed':
            track(member, 'Referral Claimed')
        else:
            track(member, 'Referral Pro Granted', role=role, days=program.DAYS)
    return bool(events)


def qualifying_speech(conversation: 'Conversation') -> bool:
    return (
        conversation.status == 'completed'
        and conversation.source in {'omi', 'friend', 'phone', 'desktop', 'apple_watch', 'sdcard', 'phone_call'}
        and not conversation.recording
        and not conversation.home_hidden
        and not conversation.summary_retryable
        and conversation.kind in (None, 'conversation')
        and conversation.content_kind in (None, 'conversation')
        and not (conversation.external_data and 'text' in conversation.external_data)
        and any(seg.end > seg.start and bool(seg.text.strip()) for seg in conversation.transcript_segments)
    )


def on_completion(uid: str, conversation: 'Conversation') -> None:
    if qualifying_speech(conversation):
        source = ConversationEffectSource(
            conversation.id, conversation.sync_content_revision, conversation.finalization_owner_epoch
        )
        # The durable fanout must retry a failed receipt before acknowledging delivery.
        apply(uid, completed_speech=source)


def reconcile(uid: str, settled_stripe_id: str | None = None) -> None:
    try:
        apply(uid, settled_stripe_id=settled_stripe_id)
    except Exception:
        # A referral outage must not block subscription reads.
        record_fallback(
            component='other',
            from_mode='referral_reconciliation',
            to_mode='none',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
