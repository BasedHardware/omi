"""HS256 login token for the support-chat messenger (Intercom Messenger Security)."""

import os
import time
from typing import Any, Optional

import jwt

SECRET_ENV = 'INTERCOM_MESSENGER_SECRET_KEY'
TOKEN_TTL_SECONDS = 3600


def support_chat_secret() -> Optional[str]:
    """The messenger signing key, or None while it is not provisioned."""
    return os.getenv(SECRET_ENV, '').strip() or None


def sign_support_chat_token(uid: str, email: Optional[str], secret: str) -> str:
    """Sign the claims Intercom requires: ``user_id``, plus ``email`` when known, and ``exp``."""
    claims: dict[str, Any] = {'user_id': uid, 'exp': int(time.time()) + TOKEN_TTL_SECONDS}
    if email:
        claims['email'] = email
    return jwt.encode(claims, secret, algorithm='HS256')
