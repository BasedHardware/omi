"""Firestore reads of the skip-day silence push (utils/other/skip_day_silence_push.py).

None of them writes. The pendant-row scan is a collection-group query served by the
``(source, created_at)`` index (``conversations_v3_active_legacy_meter``); the time zone read is a
keyed batch get.
"""

from datetime import datetime
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, cast

# Fields of a pendant row the scan reads: enough for its end and the phone app's word on it.
_ROW_FIELDS = ['created_at', 'finished_at', 'recorded_end', 'client_platform']
# The phone app names its platform on every capture it relays (database/notifications.py).
_PHONE_APP_PLATFORMS = ('ios', 'android')
# Keyed reads per batch get.
_BATCH = 300


class PendantRow(NamedTuple):
    """One conversation row of a pendant source, as the wearer index reads it."""

    uid: str
    created_at: datetime
    ended_at: datetime  # its end when stored, else its start
    phone_relayed: bool  # the phone app relayed it and named it a pendant's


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


def get_pendant_rows(
    source: str, since: datetime, until: datetime, limit: int, *, firestore_client: Any = None
) -> List[PendantRow]:
    """Up to ``limit`` conversation rows of every account with this ``source`` created in
    ``[since, until)``, oldest first. Rows outside ``users/{uid}/conversations`` are skipped."""
    from google.cloud.firestore_v1.base_query import FieldFilter

    client = _client(firestore_client)
    query = (
        client.collection_group('conversations')
        .where(filter=FieldFilter('source', '==', source))
        .where(filter=FieldFilter('created_at', '>=', since))
        .where(filter=FieldFilter('created_at', '<', until))
        .order_by('created_at')
        .limit(limit)
        .select(_ROW_FIELDS)
    )
    rows: List[PendantRow] = []
    for doc in query.stream():
        parts = doc.reference.path.split('/')
        fields = _fields(doc)
        created_at = fields.get('created_at')
        if len(parts) != 4 or parts[0] != 'users' or not isinstance(created_at, datetime):
            continue
        ends = [fields.get(name) for name in ('finished_at', 'recorded_end')]
        rows.append(
            PendantRow(
                uid=parts[1],
                created_at=created_at,
                ended_at=max([created_at] + [end for end in ends if isinstance(end, datetime)]),
                phone_relayed=fields.get('client_platform') in _PHONE_APP_PLATFORMS,
            )
        )
    return rows


def get_mobile_app_last_active(uid: str, *, firestore_client: Any = None) -> Optional[datetime]:
    """When the account's phone app last called the API (``last_active_at_mobile``, written at most
    every 10 minutes on any authenticated request); None when never or when the account is gone."""
    doc = _client(firestore_client).collection('users').document(uid).get(field_paths=['last_active_at_mobile'])
    value = _fields(doc).get('last_active_at_mobile') if doc.exists else None
    return value if isinstance(value, datetime) else None


def get_time_zones(uids: Sequence[str], *, firestore_client: Any = None) -> Dict[str, Optional[str]]:
    """The stored time zone of each account that exists, None when it has none. Keyed reads."""
    client = _client(firestore_client)
    users = client.collection('users')
    zones: Dict[str, Optional[str]] = {}
    for start in range(0, len(uids), _BATCH):
        refs = [users.document(uid) for uid in uids[start : start + _BATCH]]
        for doc in client.get_all(refs, field_paths=['time_zone']):
            if not doc.exists:
                continue
            zone = _fields(doc).get('time_zone')
            zones[str(doc.id)] = zone if isinstance(zone, str) and zone else None
    return zones
