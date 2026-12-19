"""Firestore reads of the wear reactivation sequence (utils/other/wear_reactivation.py).

None of them writes. The paired-owner page is an indexed read of ``users`` ordered by
``first_device_paired_at`` (populated alongside ``paired_pendants`` by ``device_pairing_state``),
so phone-only accounts are never scanned and the sweep reads zero ``conversations`` rows. The
pendant conversation read runs only in ``_consider`` right before a due step, served by the
``conversations_source_created`` index.
"""

from datetime import datetime
from typing import Any, Dict, List, NamedTuple, Optional, Tuple, cast

from models.pre_pairing_quarantine import is_pre_pairing_quarantined, utc_datetime

# Conversation sources an Omi pendant writes, and the platforms the phone app names on what it
# relays (database/notifications.py; a test pins the two).
_PENDANT_SOURCES = ('omi', 'friend')
_PHONE_APP_PLATFORMS = ('ios', 'android')
_PAIRED_ACCOUNT_FIELDS = ['time_zone', 'first_device_paired_at', 'paired_pendants']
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
    """One paired-pendant account of a sweep page."""

    uid: str
    time_zone: Optional[str]
    first_device_paired_at: Optional[datetime] = None
    last_pendant_seen_at: Optional[datetime] = None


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


def _pairing_timestamps(fields: Dict[str, Any]) -> Tuple[Optional[datetime], Optional[datetime]]:
    """Return ``(first_device_paired_at, latest_seen_at)`` from a user document's pairing state."""
    first_paired = utc_datetime(fields.get('first_device_paired_at'))
    candidates: List[datetime] = [first_paired] if first_paired is not None else []
    pendants = fields.get('paired_pendants')
    if isinstance(pendants, dict):
        for entry in pendants.values():
            if not isinstance(entry, dict):
                continue
            for key in ('last_seen_at', 'first_paired_at'):
                ts = utc_datetime(entry.get(key))
                if ts is not None:
                    candidates.append(ts)
    return first_paired, (max(candidates) if candidates else None)


def get_paired_accounts_page(
    after: Optional[Tuple[datetime, str]], limit: int, *, firestore_client: Any = None
) -> List[Account]:
    """Up to ``limit`` accounts that have paired a pendant, ordered by ``(first_device_paired_at, __name__)``.

    Firestore excludes documents missing ``first_device_paired_at`` via its automatic single-field
    index, so phone-only accounts are never read.
    """
    client = _client(firestore_client)
    users = client.collection('users')
    query = users.order_by('first_device_paired_at').order_by('__name__')
    if after is not None:
        after_paired_at, after_uid = after
        query = query.start_after({'first_device_paired_at': after_paired_at, '__name__': users.document(after_uid)})
    page: List[Account] = []
    for doc in query.limit(limit).select(_PAIRED_ACCOUNT_FIELDS).stream():
        fields = _fields(doc)
        zone = fields.get('time_zone')
        first_paired, last_seen = _pairing_timestamps(fields)
        page.append(
            Account(
                str(doc.id),
                zone if isinstance(zone, str) and zone else None,
                first_paired,
                last_seen,
            )
        )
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
