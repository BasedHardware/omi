"""Released client metadata hint; Dream eligibility is independent of channel."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from google.cloud import firestore
from pydantic import BaseModel, ConfigDict, Field

from config.dream_agent import mode
from database._client import get_firestore_client, run_transactional
from database.conversation_effect_fence import ConversationEffectFenced, require_active_account
from utils.other import endpoints as auth

router = APIRouter()


class ReleaseChannel(BaseModel):
    model_config = ConfigDict(extra='forbid')
    release_channel: Literal['testflight', 'app_store', 'dev']
    app_build: int | None = Field(default=None, ge=1, strict=True)


@router.put('/v1/users/release-channel', status_code=204)
def record_channel(body: ReleaseChannel, uid: str = Depends(auth.get_current_user_uid)):
    if mode() == 'off':
        raise HTTPException(status_code=404, detail='dream_disabled')
    # The channel/build are client assertions, scoped to this caller's own user doc.
    # Always replace the optional build so an old qualifying build cannot linger.
    # Fence atomically against account_deletions/{uid} so an in-flight call cannot
    # recreate users/{uid} during or after an account wipe.
    client = get_firestore_client()
    user_ref = client.collection('users').document(uid)

    @firestore.transactional
    def _write(transaction):
        require_active_account(transaction, client, uid)
        transaction.set(
            user_ref,
            {'dream_release_channel': body.release_channel, 'dream_app_build': body.app_build},
            merge=True,
        )

    try:
        run_transactional(client, _write, transient=True)
    except ConversationEffectFenced:
        raise HTTPException(
            status_code=403,
            detail={'code': 'account_deletion_in_progress', 'retryable': False},
        )
