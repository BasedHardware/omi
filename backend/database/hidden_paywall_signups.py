"""Storage reads behind ``utils.hidden_paywall_signups``: account age, and one count per account."""

from typing import Any

from database import redis_db
from database._client import get_firestore_client
from database.firestore_retry import within

_CLAIM_TTL_SECONDS = 60 * 60 * 48  # outlives the 24h new-account window


def get_signup_at(uid: str, *, firestore_client: Any = None) -> Any:
    """When the account was first seen from an app (``signup_platform_at``); None when not stamped yet."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = client.collection('users').document(uid).get(field_paths=['signup_platform_at'], **within(5))
    return (snapshot.to_dict() or {}).get('signup_platform_at') if snapshot.exists else None


def claim_hidden_paywall_signup(uid: str) -> bool:
    """True the first time this account is counted; the app reads its subscription many times."""
    with redis_db.bounded_redis():
        client = redis_db.request_deadline_redis_client()
    return client.set(f'users:{uid}:hidden_paywall_signup', '1', ex=_CLAIM_TTL_SECONDS, nx=True) is not None
