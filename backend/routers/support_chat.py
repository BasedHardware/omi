"""Identifies the signed-in person to support chat (see utils.support_chat_token)."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from utils import support_chat_token
from utils.other.endpoints import get_current_user_uid_no_byok_validation

router = APIRouter()


class SupportChatTokenResponse(BaseModel):
    token: str = Field(description='JWT the app hands to the Intercom SDK before it logs in')
    user_id: str = Field(description='The account the token is signed for')
    expires_in: int = Field(description='Seconds until the token expires')


# A rejected provider key must not keep someone from being recognized by Support.
@router.post('/v1/users/support-chat-token', tags=['users'], response_model=SupportChatTokenResponse)
def create_support_chat_token(
    uid: str = Depends(get_current_user_uid_no_byok_validation),
) -> SupportChatTokenResponse:
    """Signs a short-lived support chat token for the caller. 404 while no secret is configured;
    the app then opens chat without one."""
    token = support_chat_token.mint(uid, datetime.now(timezone.utc))
    if token is None:
        raise HTTPException(status_code=404, detail='Support chat token unavailable')
    return SupportChatTokenResponse(
        token=token, user_id=uid, expires_in=int(support_chat_token.LIFETIME.total_seconds())
    )
