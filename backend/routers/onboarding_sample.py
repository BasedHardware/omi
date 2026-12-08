"""POST /v1/onboarding/seed-conversation: the sample conversation for an owner who skipped their first one.

The app calls it once at the end of onboarding. It creates at most one sample per account, and only when:

- the body carries ``{"client": "seed_v1"}``. Released builds post an empty body and get a no-op 200,
  so nothing changes for them;
- the server-only Omi flag ``onboarding-sample-conversation`` is on for the caller (missing rule = off);
- the account never had a sample. A retry, a second device, or a call after the owner deleted it is a no-op.

See ``utils/conversations/onboarding_sample.py`` for what the sample is and what it never does.
"""

import logging
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel

import database.onboarding_sample as onboarding_sample_db
from database.dream_dirty import dream_writing
from utils import omi_flags
from utils.conversations import lifecycle
from utils.conversations import onboarding_sample
from utils.other import endpoints as auth

logger = logging.getLogger(__name__)

router = APIRouter()


class SeedSampleConversationRequest(BaseModel):
    client: Optional[str] = None


class SeedSampleConversationResponse(BaseModel):
    created: bool
    conversation_id: Optional[str] = None
    outcome: Literal['created', 'already_seeded', 'not_requested', 'disabled', 'no_account']


def _flag_on(uid: str) -> bool:
    rule = omi_flags.resolve(onboarding_sample.ONBOARDING_SAMPLE_FLAG_KEY, uid)
    return rule is not None and rule.enabled


def _write_sample(uid: str) -> None:
    # The sample is fixed copy, not the owner's speech: it must not wake the Dream agent.
    token = dream_writing.set(True)
    try:
        lifecycle.create_completed_conversation(
            uid, onboarding_sample.build(uid, datetime.now(timezone.utc)), idempotent=True
        )
    finally:
        dream_writing.reset(token)


@router.post(
    '/v1/onboarding/seed-conversation',
    response_model=SeedSampleConversationResponse,
    tags=['onboarding'],
)
def seed_onboarding_conversation(
    request: Optional[SeedSampleConversationRequest] = Body(None),
    uid: str = Depends(auth.get_current_user_uid),
):
    if request is None or request.client != onboarding_sample.CLIENT_MARKER:
        return SeedSampleConversationResponse(created=False, outcome='not_requested')
    if not _flag_on(uid):
        return SeedSampleConversationResponse(created=False, outcome='disabled')
    conversation_id = onboarding_sample.conversation_id(uid)
    claimed = onboarding_sample_db.claim(uid, conversation_id)
    if claimed is None:
        return SeedSampleConversationResponse(created=False, outcome='no_account')
    if not claimed:
        return SeedSampleConversationResponse(created=False, conversation_id=conversation_id, outcome='already_seeded')
    try:
        _write_sample(uid)
    except Exception:
        onboarding_sample_db.release(uid)
        raise
    logger.info('onboarding_sample created uid=%s', uid)
    return SeedSampleConversationResponse(created=True, conversation_id=conversation_id, outcome='created')
