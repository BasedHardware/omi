"""Stretches of recorded time whose saved sound an owner's phone is asked to send again.

``users/{uid}/audio_resend/{page}``: ``{'windows': {id: {start, end, attempts, day, days, pieces}}, 'last': bool,
'consent': int, 'phone': counts, 'sent': {dYYYYMMDD: {uploads, bytes}}}``, pages numbered from 0. An operator script writes
them. A finished window is removed from its page, and the account wipe erases the rest with the user subtree. Pages are
read by number, so there is no query and no index. ``consent`` is what ``consent`` said when the page was written;
``phone`` is what a phone says it still has; ``sent`` is what phones sent for it.
"""

from typing import Any

from google.api_core.exceptions import NotFound
from google.cloud import firestore

from database._client import get_firestore_client
from database.account_deletion_marker import account_deletion_document, account_deletion_firestore_client
from database.batch_account_authority_schema import SPEAKER_PRIVACY_VERSION, account_recording_policy_denies
from database.legal_holds import read_legal_hold

COLLECTION = 'audio_resend'
PAGES = 100  # The most one owner can have.
OWNER_FIELDS = ('private_cloud_sync_enabled', 'deleted', 'deletion_requested_at', SPEAKER_PRIVACY_VERSION)


def consent(uid: str) -> int | None:
    """The owner's consent version, read now, or None for an account that is left alone.

    Left alone: cloud sync off, any deletion marker or request (also one that was taken back), a legal hold. Every
    change of cloud sync raises the version, so sync that went off and on again shows even though it is on.
    """
    client = account_deletion_firestore_client()
    user = client.collection('users').document(uid).get(field_paths=list(OWNER_FIELDS))
    owner = user.to_dict() or {}
    if not user.exists or account_recording_policy_denies(owner):
        return None
    if owner.get('deleted') or owner.get('deletion_requested_at'):
        return None
    if account_deletion_document(uid, firestore_client=client).get().exists:
        return None
    if (read_legal_hold(uid, firestore_client=client) or {}).get('active'):
        return None
    version = owner.get(SPEAKER_PRIVACY_VERSION, 0)
    if type(version) is not int:
        raise ValueError('the consent version is not a number')
    return version


def _page(client: Any, uid: str, page: int) -> Any:
    return client.collection('users').document(uid).collection(COLLECTION).document(str(page))


def read(uid: str, page: int) -> dict[str, Any] | None:
    return _page(get_firestore_client(), uid, page).get().to_dict()


def write(uid: str, page: int, windows: dict[str, dict[str, Any]], *, last: bool, consent: int) -> None:
    _page(get_firestore_client(), uid, page).set({'windows': windows, 'last': last, 'consent': consent})


def clear(uid: str, first: int = 0) -> None:
    """Take an owner's list back, from page ``first`` on."""
    client = get_firestore_client()
    batch = client.batch()
    for page in range(first, PAGES):
        batch.delete(_page(client, uid, page))
    batch.commit()


def _change(uid: str, page: int, window: str, fields: dict[str, Any]) -> None:
    """Change a stretch that is still on its page. One that another phone finished meanwhile never comes back in part."""
    client = get_firestore_client()
    ref = _page(client, uid, page)

    @firestore.transactional
    def apply(transaction: Any) -> None:
        row = ref.get(transaction=transaction).to_dict() or {}
        if window in row.get('windows', {}):
            transaction.update(ref, fields)

    apply(client.transaction())


def finish(uid: str, page: int, window: str) -> None:
    _change(uid, page, window, {f'windows.{window}': firestore.DELETE_FIELD})


def missed(uid: str, page: int, window: str) -> None:
    _change(uid, page, window, {f'windows.{window}.attempts': firestore.Increment(1)})


def begin(uid: str, page: int, window: str, day: str, *, first: bool, size: int) -> None:
    """Count an upload of this stretch before anything is done with it, and its day if it is the ``first`` that day."""
    on = f"sent.d{day.replace('-', '')}"  # A field path takes neither a dash nor a leading digit.
    sent = {f'{on}.uploads': firestore.Increment(1), f'{on}.bytes': firestore.Increment(size)}
    days = {f'windows.{window}.day': day, f'windows.{window}.days': firestore.Increment(1)} if first else {}
    _change(uid, page, window, {**days, **sent})


def report(uid: str, page: int, counts: dict[str, float]) -> None:
    try:
        # An update never creates the page, so a request that outlives an account wipe writes nothing.
        _page(get_firestore_client(), uid, page).update({'phone': counts})
    except NotFound:
        pass
