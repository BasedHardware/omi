"""Owns the account check for calls made with an app's own key.

An app key carries no session of the person it acts for, so every app-key route must call this after it
has verified the key and that the person enabled the app, and before it reads or writes their data.
"""

import logging

from fastapi import HTTPException

from database.account_deletion_marker import account_deletion_blocks_user_work

logger = logging.getLogger(__name__)


def require_account_open_to_apps(uid: str, refusal: str = 'App is not enabled for this user') -> None:
    """Refuse an account in deletion in the words used for an app the person never enabled.

    Uses the same cached status as the person's own requests, so it follows a cancelled deletion at once.
    An unreadable status is a retryable 503, never permission.
    """
    try:
        blocked = account_deletion_blocks_user_work(uid)
    except Exception as error:
        logger.error('App access check unavailable error_type=%s', type(error).__name__)
        raise HTTPException(
            status_code=503, detail='Temporarily unavailable. Try again shortly.', headers={'Retry-After': '1'}
        ) from error
    if blocked:
        raise HTTPException(status_code=403, detail=refusal)
