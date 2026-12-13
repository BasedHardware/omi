"""Validate the shared admin key presented in request headers."""

import hmac
import os


def has_valid_admin_key(secret_key: str | None) -> bool:
    admin_key = os.getenv('ADMIN_KEY')
    if not secret_key or not admin_key:
        return False
    try:
        return hmac.compare_digest(secret_key.encode('utf-8'), admin_key.encode('utf-8'))
    except UnicodeEncodeError:
        return False
