"""One transaction serializes claims, first speech, and the inviter's rolling cap."""

from contextlib import ExitStack
import time
from typing import Any

from google.cloud import firestore

from config import pro_referral as program
from config.subscription_promo import PROMO_FIELD
from database._client import get_customer_firestore_client, run_transactional
from database.conversation_effect_fence import (
    ConversationEffectFenced,
    ConversationEffectSource,
    require_active_account,
)
from database.fsr_read_cache import writing

_FIELDS = ['referral', 'referral_speech_at', 'referral_rewards', 'subscription', PROMO_FIELD, program.CREDIT]


def apply_referral(
    uid: str,
    *,
    inviter: str | None = None,
    completed_speech: ConversationEffectSource | None = None,
    firestore_client: Any | None = None,
) -> list[tuple[str, str]]:
    """Return only committed events. A refresh with neither input redeems deferred credit."""
    if not program.enabled(uid) or inviter == uid or (inviter is not None and not program.enabled(inviter)):
        return []
    client = firestore_client or get_customer_firestore_client()
    owner = client.collection('users').document(uid)

    @firestore.transactional
    def apply(tx: Any) -> list[tuple[str, str]]:
        now = int(time.time())
        require_active_account(tx, client, uid)
        snapshot = owner.get(field_paths=_FIELDS, transaction=tx)
        data: dict[str, Any] = snapshot.to_dict() or {}
        claim: dict[str, Any] = data.get('referral') or {}
        if inviter and claim:
            return []

        patch, grants = program.credit_patch(data, now, 'friend' if inviter else None)
        events = [(uid, role) for role in grants]
        if completed_speech and not data.get('referral_speech_at'):
            completed_speech.validate(tx, client, uid)
            patch['referral_speech_at'] = now
        if inviter:
            claim = {'program': program.PROGRAM, 'referrer_uid': inviter, 'claimed_at': now}
            patch['referral'] = claim
            events.insert(0, (uid, 'claimed'))

        speech = completed_speech or data.get('referral_speech_at')
        pending = claim.get('program') == program.PROGRAM and not claim.get('outcome')
        if inviter or (speech and pending):
            other_uid = claim.get('referrer_uid')
            if not isinstance(other_uid, str) or not program.enabled(other_uid) or other_uid == uid:
                return []
            require_active_account(tx, client, other_uid)
            other = client.collection('users').document(other_uid)
            profile = other.get(field_paths=_FIELDS, transaction=tx).to_dict()
            if profile is None or (profile.get('referral') or {}).get('referrer_uid') == uid:
                return []
            if speech:
                rewards = [ts for ts in profile.get('referral_rewards', []) if ts > now - program.MONTH]
                if len(rewards) >= 3:
                    patch['referral'] = {**claim, 'outcome': 'capped'}
                else:
                    reward, roles = program.credit_patch(profile, now, 'inviter')
                    reward['referral_rewards'] = [*rewards, now]
                    tx.update(other, reward)
                    events.extend((other_uid, role) for role in roles)
                    patch['referral'] = {**claim, 'outcome': 'earned', 'earned_at': now}
        if patch:
            if snapshot.exists:
                tx.update(owner, patch)
            else:
                tx.set(owner, patch, merge=True)
        return events

    # Both members may receive access in this transaction, including on a replay
    # of the first speech receipt that arrived before signup claimed the link.
    with ExitStack() as stack:
        for member in program.qa_pair():
            stack.enter_context(writing('subscription_cache', member))
        try:
            return run_transactional(client, apply, transient=True)
        except ConversationEffectFenced:
            return []
