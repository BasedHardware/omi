"""Firestore reads of the wear reactivation sequence (utils/other/wear_reactivation.py).

None of them writes. The account page is a key-ordered read of ``users``; the pendant read is one
account's newest rows of a pendant source, served by the ``conversations_source_created`` index.
"""

from datetime import datetime
from typing import Any, Dict, List, NamedTuple, Optional, Tuple, cast

from models.pre_pairing_quarantine import is_pre_pairing_quarantined

# Conversation sources an Omi pendant writes, and the platforms the phone app names on what it
# relays (database/notifications.py; a test pins the two).
_PENDANT_SOURCES = ('omi', 'friend')
_PHONE_APP_PLATFORMS = ('ios', 'android')
_PENDANT_FIELDS = [
    'created_at',
    'finished_at',
    'recorded_end',
    'client_platform',
    'recording_pieces',
    'v3_recording_ids',
    'pre_pairing_quarantined',
    'home_hidden_reason',
]
# Recordings of the newest row offered as proof when no row read names a platform.
_MAX_PROOF_RECORDINGS = 3


class Account(NamedTuple):
    """One account of a sweep page."""

    uid: str
    time_zone: Optional[str]


class PendantHistory(NamedTuple):
    """What an account's newest pendant-source rows say."""

    last_end: datetime  # the latest end (start when none is stored) of the rows read
    proven: bool  # the phone app relayed one of them and named it a pendant's
    recording_ids: Tuple[str, ...]  # recordings the newest row was cut from, when none is proven


def _client(firestore_client: Any) -> Any:
    if firestore_client is not None:
        return firestore_client
    # Imported at call time: the notifications job's tests load this module beside stubbed
    # database modules, and importing the client module loads the Firestore SDK.
    from ._client import get_firestore_client

    return get_firestore_client()


def _fields(doc: Any) -> Dict[str, Any]:
    raw: object = doc.to_dict()
    return cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}


def get_accounts_page(after_uid: Optional[str], limit: int, *, firestore_client: Any = None) -> List[Account]:
    """Up to ``limit`` accounts in key order after ``after_uid`` (from the first when None)."""
    client = _client(firestore_client)
    users = client.collection('users')
    query = users.order_by('__name__')
    if after_uid:
        query = query.start_after({'__name__': users.document(after_uid)})
    page: List[Account] = []
    for doc in query.limit(limit).select(['time_zone']).stream():
        zone = _fields(doc).get('time_zone')
        page.append(Account(str(doc.id), zone if isinstance(zone, str) and zone else None))
    return page


def get_pendant_history(uid: str, rows: int, *, firestore_client: Any = None) -> Optional[PendantHistory]:
    """The account's newest ``rows`` conversations of a pendant source; None when it has none.

    A hidden v3 recording row counts on purpose: a recording is the pendant at work. A row kept
    from before the pendant was paired does not.
    """
    from google.cloud.firestore_v1.base_query import FieldFilter

    client = _client(firestore_client)
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('source', 'in', list(_PENDANT_SOURCES)))
        .order_by('created_at', direction='DESCENDING')
        .limit(rows)
        .select(_PENDANT_FIELDS)
    )
    last_end: Optional[datetime] = None
    proven = False
    newest_recordings: Optional[Tuple[str, ...]] = None
    for doc in query.stream():
        fields = _fields(doc)
        created_at = fields.get('created_at')
        if not isinstance(created_at, datetime) or is_pre_pairing_quarantined(fields):
            continue
        ends = [fields.get(name) for name in ('finished_at', 'recorded_end')]
        end = max([created_at] + [value for value in ends if isinstance(value, datetime)])
        last_end = end if last_end is None else max(last_end, end)
        proven = proven or fields.get('client_platform') in _PHONE_APP_PLATFORMS
        if newest_recordings is None:
            worded, pieces = fields.get('v3_recording_ids'), fields.get('recording_pieces')
            named = list(worded) if isinstance(worded, list) else []
            named += [
                piece.get('recording_id')
                for piece in (pieces if isinstance(pieces, list) else ())
                if isinstance(piece, dict)
            ]
            newest_recordings = tuple(dict.fromkeys(rid for rid in named if isinstance(rid, str) and rid))
    if last_end is None:
        return None
    recordings = () if proven else (newest_recordings or ())[:_MAX_PROOF_RECORDINGS]
    return PendantHistory(last_end, proven, recordings)
