"""Signed login token for the mobile support-chat messenger.

Key and provisioning: ``backend/docs/runtime-env-reference.md`` (Support chat signing key).
"""

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from database.auth import get_user_from_uid
from utils.other import endpoints as auth
from utils.support_chat_token import TOKEN_TTL_SECONDS, sign_support_chat_token, support_chat_secret

router = APIRouter()


class SupportChatTokenResponse(BaseModel):
    token: str = Field(description='HS256 token the app hands to the messenger before login')
    user_id: str = Field(description='Account the token was signed for')
    expires_in: int = Field(description='Seconds until the token expires')


@router.post('/v1/users/support-chat-token', response_model=SupportChatTokenResponse, tags=['users'])
def create_support_chat_token(
    response: Response, uid: str = Depends(auth.get_current_user_uid)
) -> SupportChatTokenResponse:
    """Sign a short-lived support-chat token for the caller.

    404 means "not available", the same answer a server without this route gives. The app then
    logs in to support chat without a token.
    """
    secret = support_chat_secret()
    if not secret:
        raise HTTPException(status_code=404, detail='support_chat_token_unavailable')
    user = get_user_from_uid(uid)
    # An unverified address is the person's claim, not a fact we can sign for.
    email = user.get('email') if user and user.get('email_verified') is True else None
    response.headers['Cache-Control'] = 'no-store'
    return SupportChatTokenResponse(
        token=sign_support_chat_token(uid, email, secret), user_id=uid, expires_in=TOKEN_TTL_SECONDS
    )
