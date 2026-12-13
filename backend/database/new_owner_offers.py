"""New-owner price windows, one document per reader (``utils.new_owner_offer`` owns the rules)."""

from datetime import datetime
from typing import Any, Optional

from google.api_core.exceptions import AlreadyExists

from database import _client

COLLECTION = 'new_owner_offers'


def read_record(uid: str, *, firestore_client: Optional[Any] = None) -> Optional[dict[str, Any]]:
    client = firestore_client or _client.get_firestore_client()
    snapshot = client.collection(COLLECTION).document(uid).get()
    return snapshot.to_dict() if snapshot.exists else None


def create_record(
    uid: str, record: dict[str, Any], *, firestore_client: Optional[Any] = None
) -> Optional[dict[str, Any]]:
    """Create the window; if another request created it first, return theirs (never overwrite)."""
    client = firestore_client or _client.get_firestore_client()
    try:
        client.collection(COLLECTION).document(uid).create(record)
        return record
    except AlreadyExists:
        return read_record(uid, firestore_client=client)


def mark_last_call_sent(uid: str, at: datetime, *, firestore_client: Optional[Any] = None) -> None:
    client = firestore_client or _client.get_firestore_client()
    client.collection(COLLECTION).document(uid).update({'last_call_sent_at': at})


def mark_redeemed(uid: str, at: datetime, *, firestore_client: Optional[Any] = None) -> None:
    client = firestore_client or _client.get_firestore_client()
    client.collection(COLLECTION).document(uid).update({'redeemed_at': at})


def closing_between(
    after: datetime, until: datetime, limit: int, *, firestore_client: Optional[Any] = None
) -> list[tuple[str, dict[str, Any]]]:
    """Windows whose ``expires_at`` is in (after, until], soonest first, at most ``limit``."""
    client = firestore_client or _client.get_firestore_client()
    query = (
        client.collection(COLLECTION)
        .where('expires_at', '>', after)
        .where('expires_at', '<=', until)
        .order_by('expires_at')
        .limit(limit)
    )
    return [(snapshot.id, snapshot.to_dict()) for snapshot in query.stream()]
