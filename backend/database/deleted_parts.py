"""The recordings of one person that carry a deleted part, and their stored lines, for the account export."""

from datetime import datetime, timedelta
from typing import Any, Mapping

from google.cloud.firestore_v1 import FieldFilter

from database import conversations
from database.transcript_pointer import TranscriptShredded
from utils.other.portability_read import iter_portability_guarded

PAGE = 1000
FIELDS = ['client_device_id', 'deleted_spans']
Line = tuple[datetime, datetime, Mapping[str, Any]]


def recordings(uid: str, *, firestore_client: Any) -> list[dict[str, Any]]:
    """Each with its ``deleted_spans``, a deleted recording included. One light read of every recording."""
    query = (
        firestore_client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('recording', '==', True))
        .select(FIELDS)
        .order_by('__name__')
        .limit(PAGE)
    )
    found: list[dict[str, Any]] = []
    page = list(iter_portability_guarded(query.stream()))
    while page:
        rows = [{**(doc.to_dict() or {}), 'id': doc.id} for doc in page]
        found.extend(row for row in rows if row.get('deleted_spans'))
        page = list(iter_portability_guarded(query.start_after(page[-1]).stream())) if len(page) == PAGE else []
    return found


def lines(row: Mapping[str, Any], segments: Any) -> list[Line]:
    """When each spoken line was recorded, by the builder's clock. Raises ValueError if a line has no time."""
    origin = row.get('started_at') or row.get('recorded_start')
    timed: list[Line] = []
    for segment in segments:
        if str(segment.get('text') or '').strip():
            if not isinstance(origin, datetime):
                raise ValueError('line without a time')
            start = float(segment.get('start') or 0)
            end = max(float(segment.get('end') or 0), start)
            timed.append((origin + timedelta(seconds=start), origin + timedelta(seconds=end), segment))
    return timed


def stored(uid: str, cid: str, *, firestore_client: Any) -> tuple[dict[str, Any], list[Line]]:
    """One row and its lines. No lines once their key is destroyed. Raises if they cannot be read."""
    row = conversations.get_conversation_raw_snapshot(uid, cid, firestore_client=firestore_client) or {}
    try:
        segments = conversations.decode_transcript_segments_verified(
            uid, row.get('transcript_segments') or [], bool(row.get('transcript_segments_compressed'))
        )
    except TranscriptShredded:
        segments = []
    return row, lines(row, segments)
