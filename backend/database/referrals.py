"""One QA pair. Refresh checks for speech outside the transaction and fences the result at commit."""

import time
from typing import Any, NamedTuple

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config import historical_tier, pro_referral as program
from config.subscription_promo import PROMO_FIELD
from database import conversations, go_paid_release
from database._client import get_customer_firestore_client, run_transactional
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.conversation_effect_fence import (
    ConversationEffectFenced,
    ConversationEffectSourceChanged,
    ProfileConversationInput,
    require_active_account,
)
from database.fsr_read_cache import writing
from database.transcript_pointer import decode_stored_transcript
from utils.observability.fallback import record_fallback

_PAGE_SIZE = 16
_FIELDS = ['referral', 'referral_pending', 'referral_rewards', 'subscription', PROMO_FIELD, program.CREDIT]


def has_pending(uid: str, friend: str) -> bool:
    owner = get_customer_firestore_client().collection('users').document(uid)
    data = owner.get(field_paths=['referral_pending'], timeout=2, retry=None).to_dict() or {}
    return program.binding(friend, uid) in data.get('referral_pending', [])


def qualifying_speech(uid: str, row: dict[str, Any]) -> bool:
    if (
        row.get('status') != 'completed'
        or row.get('source') not in {'omi', 'friend', 'phone', 'desktop', 'apple_watch', 'sdcard', 'phone_call'}
        or not conversations.is_visible_conversation(row, hide_home=True)
        or historical_tier.is_historical(row)
        or any(
            row.get(key)
            for key in (
                'is_locked',
                'summary_retryable',
                'sync_merged_into',
                'backfilled',
                'terminal_no_derived_effects',
            )
        )
        or row.get('kind') not in (None, 'conversation')
        or row.get('content_kind') not in (None, 'conversation')
        or 'text' in (row.get('external_data') or {})
        or not row.get('transcript_segments')
    ):
        return False
    try:
        segments = decode_stored_transcript(
            uid, row['transcript_segments'], bool(row.get('transcript_segments_compressed')), require_decryption=True
        )
        return any(seg.get('end', 0) > seg.get('start', 0) and (seg.get('text') or '').strip() for seg in segments)
    except Exception:
        # Neither the transcript nor its decoder error is safe to log. Try the next row.
        record_fallback(
            component='other', from_mode='referral_transcript', to_mode='none', reason='unavailable', outcome='degraded'
        )
        return False


class SpeechPage(NamedTuple):
    after: list | None
    cursor: list | None
    speech: ProfileConversationInput | None = None


def recent_speech(friend: str, *, firestore_client: Any | None = None) -> SpeechPage | None:
    client = firestore_client or get_customer_firestore_client()
    if account_deletion_blocks_user_work(friend, firestore_client=client, fresh=True):
        return None
    profile = client.collection('users').document(friend)
    data = profile.get(field_paths=['referral'], timeout=2, retry=None).to_dict() or {}
    after = (data.get('referral') or {}).get('cursor')
    query = (
        profile.collection('conversations')
        .where(filter=FieldFilter('status', '==', 'completed'))
        .order_by('created_at', direction=firestore.Query.DESCENDING)
        .order_by('__name__', direction=firestore.Query.DESCENDING)
        .limit(_PAGE_SIZE)
    )
    if after:
        query = query.start_after(after)
    cursor = after
    try:
        for count, doc in enumerate(query.stream(timeout=2, retry=None), 1):
            row = doc.to_dict() or {}
            speech = None
            if qualifying_speech(friend, row):
                speech = ProfileConversationInput(doc.id, row.get('sync_content_revision'), doc.update_time)
            cursor = [row['created_at'], doc.id]
            if speech or count == _PAGE_SIZE:
                return SpeechPage(after, cursor, speech)
    except Exception:
        # Decoding shares the stream's 2 seconds. Keep the rows already checked, or a slow page repeats forever.
        # The SDK raises more than API errors here: retry=None fails inside its own retry check.
        if cursor == after:
            raise
        record_fallback(
            component='other', from_mode='referral_page', to_mode='none', reason='unavailable', outcome='degraded'
        )
        return SpeechPage(after, cursor)
    # End of history. Restart at the newest row next time to pick up new or repaired speech.
    return SpeechPage(after, None) if after else None


def apply_referral(
    uid: str,
    partner: str,
    *,
    claim: bool = False,
    page: SpeechPage | None = None,
    settled_stripe_id: str | None = None,
    firestore_client: Any | None = None,
) -> list[str]:
    """Only the requesting owner can receive access in this transaction."""
    if uid == partner or {uid, partner} != program.qa_pair():
        return []
    client = firestore_client or get_customer_firestore_client()
    owner = client.collection('users').document(uid)
    other = client.collection('users').document(partner)

    @firestore.transactional
    def apply(tx: Any) -> list[str]:
        require_active_account(tx, client, uid)
        snapshot = owner.get(field_paths=_FIELDS, transaction=tx)
        data = snapshot.to_dict() or {}
        now = int(time.time())
        role = None
        patch = {}
        peer_patch = {}
        if claim or page:
            require_active_account(tx, client, partner)
            profile = other.get(field_paths=['referral'], transaction=tx).to_dict()
            if profile is None:
                return []
            prior = profile.get('referral') or {}
            binding = program.binding(partner, uid)
            if claim:
                if data.get('referral') or prior.get('referrer_uid') == uid or prior.get('binding') == binding:
                    return []
                key = program.binding(uid, partner)
                patch['referral'] = {'program': program.PROGRAM, 'binding': key, 'claimed_at': now}
                peer_patch['referral_pending'] = firestore.ArrayUnion([key])
                role = 'friend'
            elif (
                page
                and binding in data.get('referral_pending', [])
                and prior.get('binding') == binding
                and not prior.get('outcome')
            ):
                cursor, speech = page.cursor, page.speech
                if speech:
                    try:
                        speech.validate(tx, client, partner)
                        cursor = None
                    except ConversationEffectSourceChanged:
                        # Deleted or changed since the page was read. The next refresh continues after it.
                        speech = None
                # A slower refresh must not rewind a concurrent page advance.
                if prior.get('cursor') == page.after and page.after != cursor:
                    peer_patch['referral.cursor'] = cursor
                if speech:
                    rewards = [ts for ts in data.get('referral_rewards', []) if ts > now - program.MONTH]
                    patch['referral_pending'] = firestore.ArrayRemove([binding])
                    if len(rewards) >= 3:
                        peer_patch['referral.outcome'] = 'capped'
                    else:
                        role = 'inviter'
                        patch['referral_rewards'] = [*rewards, now]
                        peer_patch.update({'referral.outcome': 'earned', 'referral.earned_at': now})
        credit, grants = program.credit_patch(data, now, role, settled_stripe_id=settled_stripe_id)
        patch.update(credit)
        if peer_patch:
            tx.update(other, peer_patch)
        if PROMO_FIELD in patch:
            go_paid_release.owe(tx, client, uid)
        if patch:
            if snapshot.exists:
                tx.update(owner, patch)
            else:
                tx.set(owner, patch, merge=True)
        return ['claimed', *grants] if claim else grants

    with writing('subscription_cache', uid):
        try:
            return run_transactional(client, apply, transient=True)
        except ConversationEffectFenced:
            return []
