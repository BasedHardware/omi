"""The signed token that tells Intercom who is writing in support chat (Messenger Security).

Intercom verifies an HS256 JWT made with the workspace's messenger secret. Claims other than
``user_id`` and ``exp`` would be stored as attributes of the person, so none are added.
backend-go/internal/api/supportchat signs the same bytes.
"""

import os
from datetime import datetime, timedelta

import jwt

SECRET_ENV = 'INTERCOM_MESSENGER_SECRET'
LIFETIME = timedelta(hours=1)


def mint(uid: str, now: datetime) -> str | None:
    """A token for ``uid``, or None while this deployment has no messenger secret."""
    secret = os.getenv(SECRET_ENV, '').strip()
    if not secret:
        return None
    return jwt.encode({'user_id': uid, 'exp': int((now + LIFETIME).timestamp())}, secret, algorithm='HS256')
