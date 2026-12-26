"""Whether the text a client kept of a recording may be stored as a new conversation.

A deleted conversation leaves its mark on the recordings it was cut from, and a corrected one on itself.
The kept text knows only the recording, so it would bring back what the owner removed. Every delete and
every correction writes a row that is read here: checked in the transaction that stores the text, none
can slip in between.
"""

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, NoReturn

from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.recording_cuts import SEND_BLOCKED

CORRECTED = 'has_user_transcript_corrections'
_FIELDS = [
    'claims',
    'deleted_spans',
    SEND_BLOCKED,
    'v3_audio_erased',
    'v3_audio_purge_pending',
    'v3_rederive_live_undone',
    'deleted',
    'sync_merged_into',
    'sync_merged_from',
    'kept_by_merge',
    'started_at',
    'recorded_start',
    'finished_at',
    CORRECTED,
]


class RecordingTextRefused(Exception):
    """The owner deleted or corrected words of this recording."""


class RecordingTextUnclear(Exception):
    """The marks are damaged, or they don't tell whose words were deleted."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _unclear(reason: str) -> NoReturn:
    raise RecordingTextUnclear(reason)


def _document_id(value: Any) -> str:
    if not isinstance(value, str) or not value or '/' in value:
        _unclear('identity')
    return value


def _rows(value: Any) -> list[Mapping[str, Any]]:
    rows = value or []
    if not isinstance(rows, list) or not all(isinstance(row, Mapping) for row in rows):
        _unclear('marks')
    return rows


def _times(interval: Mapping[str, Any]) -> tuple[datetime, datetime] | None:
    start, end = interval.get('start'), interval.get('end')
    return (start, end) if isinstance(start, datetime) and isinstance(end, datetime) and start < end else None


def _overlap(one: Mapping[str, Any], other: Mapping[str, Any]) -> bool | None:
    """Whether two intervals share a moment. None when one of them has no usable times."""
    a, b = _times(one), _times(other)
    return a[0] < b[1] and b[0] < a[1] if a and b else None


def _deleted_by_owner(mark: Mapping[str, Any] | None) -> bool:
    # A merge marks the conversation it absorbed too. Its words live on.
    return mark is not None and not mark.get('kept_by_merge') and not mark.get('sync_merged_into')


def require_storable(client: Any, uid: str, recording_id: str, transaction: Any = None) -> None:
    """Return when the owner removed nothing from this recording, else raise one of the two errors above."""
    user = client.collection('users').document(uid)
    conversations, tombstones = user.collection('conversations'), user.collection(TOMBSTONES)

    def read(ids: Iterable[str]) -> dict[str, tuple[Mapping[str, Any] | None, Mapping[str, Any] | None]]:
        pairs = {cid: (conversations.document(cid), tombstones.document(cid)) for cid in ids}
        refs = [ref for pair in pairs.values() for ref in pair]
        found = {
            snapshot.reference.path: snapshot.to_dict() or {}
            for snapshot in client.get_all(refs, field_paths=_FIELDS, transaction=transaction)
            if snapshot.exists
        }
        return {cid: (found.get(row.path), found.get(mark.path)) for cid, (row, mark) in pairs.items()}

    # Where the recording's own words lie, once it became a part of another one.
    own: dict[str, Any] | None = None
    followed: set[str] = set()
    while recording_id not in followed:
        followed.add(recording_id)
        row, mark = read([recording_id])[recording_id]
        if _deleted_by_owner(mark):
            raise RecordingTextRefused
        if row is None:
            if not mark or not mark.get('sync_merged_into'):
                return
            own = {} if own is None else own
            recording_id = _document_id(mark['sync_merged_into'])
            continue
        target = row.get('sync_merged_into')
        # The server hides a conversation it made and took back itself. That is not a delete.
        hidden = row.get('deleted') and not target and not row.get('v3_rederive_live_undone')
        if hidden or row.get('v3_audio_erased') or row.get('v3_audio_purge_pending'):
            raise RecordingTextRefused

        whole = {'start': row.get('started_at') or row.get('recorded_start'), 'end': row.get('finished_at')}
        claims = _rows(row.get('claims'))
        cards = read({_document_id(claim.get('conversation_id')) for claim in claims}) if claims else {}
        # A delete can be on record before its interval is.
        deleted = [claim for claim in claims if _deleted_by_owner(cards[claim['conversation_id']][1])]
        deleted += [*_rows(row.get('deleted_spans')), *_rows(row.get(SEND_BLOCKED))]
        if deleted and own is None and row.get('sync_merged_from'):
            # Other recordings became a part of this one, and nothing says where it ended before.
            _unclear('merged_from')
        hits = {own is None or _overlap(interval, own) for interval in deleted}
        if True in hits:
            raise RecordingTextRefused
        if None in hits:
            _unclear('merged_into')
        # The corrected words are stored, so a doubt about where they lie costs nobody their text.
        corrected = [claim for claim in claims if (cards[claim['conversation_id']][0] or {}).get(CORRECTED)]
        corrected += [whole] if row.get(CORRECTED) else []
        if any(own is None or _overlap(interval, own) is not False for interval in corrected):
            raise RecordingTextRefused
        if not target:
            return
        own = whole if own is None else own
        recording_id = _document_id(target)
    _unclear('merge_loop')


def require_upload_storable(client: Any, uid: str, upload: Mapping[str, Any], transaction: Any = None) -> None:
    """The same for a conversation made from such a text, until it is shown. From then on it is its owner's to delete."""
    recording_id = (upload.get('external_data') or {}).get('from_segments_client_session_id')
    if recording_id and upload.get('status') != 'completed' and not upload.get('deferred'):
        require_storable(client, uid, recording_id, transaction)
