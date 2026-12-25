"""Stretches of recorded time whose saved sound an owner's phone is asked to send again.

``users/{uid}/audio_resend/{page}``: ``{'windows': {id: {start, end, attempts, pieces}}, 'last': bool}``, pages
numbered from 0. An operator script writes them. A finished window is removed from its page, and the account wipe
erases the rest with the user subtree. Pages are read by number, so there is no query and no index.
"""

from typing import Any

from google.api_core.exceptions import NotFound
from google.cloud import firestore

from database._client import get_firestore_client

COLLECTION = 'audio_resend'


def _page(client: Any, uid: str, page: int) -> Any:
    return client.collection('users').document(uid).collection(COLLECTION).document(str(page))


def read(uid: str, page: int) -> dict[str, Any] | None:
    return _page(get_firestore_client(), uid, page).get().to_dict()


def write(uid: str, page: int, windows: dict[str, dict[str, Any]], *, last: bool) -> None:
    _page(get_firestore_client(), uid, page).set({'windows': windows, 'last': last})


def _update(uid: str, page: int, change: dict[str, Any]) -> None:
    try:
        # An update never creates the page, so a request that outlives an account wipe writes nothing.
        _page(get_firestore_client(), uid, page).update(change)
    except NotFound:
        pass


def finish(uid: str, page: int, window: str) -> None:
    _update(uid, page, {f'windows.{window}': firestore.DELETE_FIELD})


def missed(uid: str, page: int, window: str) -> None:
    _update(uid, page, {f'windows.{window}.attempts': firestore.Increment(1)})
