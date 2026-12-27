"""Which passages a client kept of a recording may be stored as a new conversation.

A deleted conversation leaves its mark on the recordings it was cut from, and a corrected one on itself.
The kept text knows only the recording, so it would bring back what the owner removed. Its passages carry
the recording's own times, which tell those words from the untouched ones. Every delete and every
correction writes a row that is read here: checked in the transaction that stores the text, none can
slip in between.

After a silence or a reconnect the server goes on under an id of its own, which the client never learns. Those
conversations and their deletion marks name the recording, so they are looked up here too.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, NoReturn

from google.cloud.firestore_v1 import FieldFilter

from database.conversation_markers import BATCH_READ_SECONDS
from database.conversation_sources import names_a_document
from database.conversation_tombstones import COLLECTION as TOMBSTONES, RECORDING_ORIGIN, deleted_by_owner
from database.recording_cuts import SEND_BLOCKED
from models.pre_pairing_quarantine import PAIRING_READ_FIELDS, is_pre_pairing_quarantined, utc_datetime
from utils.observability.reasons import RecordingTextReason

CORRECTED = 'has_user_transcript_corrections'
# Omi's own respellings set these as well.
CORRECTION_FIELDS = ('has_transcript_corrections', 'transcript_correction_overlay')
_FIELDS = [
    'id',
    'owner_uid',
    'claims',
    'deleted_spans',
    SEND_BLOCKED,
    'v3_audio_erased',
    'v3_audio_purge_pending',
    'v3_rederive_live_undone',
    'v3_claims_transferred_to',
    'deleted',
    'sync_live_target',
    'sync_merged_into',
    'sync_merged_from',
    'kept_by_merge',
    'started_at',
    'recorded_start',
    'finished_at',
    CORRECTED,
    *CORRECTION_FIELDS,
    *PAIRING_READ_FIELDS,
]
_READ_AT_ONCE = 100
# Two-minute pieces that arrive newest first add a redirect each, so real chains get long.
_MOST_MERGES = 256
_MOST_CARDS = 500
_MOST_CONTINUATIONS = 100

Span = tuple[datetime, datetime]


class RecordingTextRefused(Exception):
    """The owner deleted or corrected these words."""

    def __init__(self, reason: RecordingTextReason = RecordingTextReason.NONE):
        super().__init__(reason)
        self.reason = reason


class RecordingTextUnclear(Exception):
    """The marks are damaged, or they don't tell which words were removed."""

    def __init__(self, reason: RecordingTextReason):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class RemovedSpeech:
    """What the owner removed from a recording, and the moment from which its passages count."""

    origin: datetime | None = None
    spans: tuple[Span, ...] = ()

    def spares(self, passage: Any) -> bool:
        """Whether no moment of this passage was removed. One that crosses an edge can't be divided."""
        if not self.spans or self.origin is None:
            return not self.spans
        read = passage.__getitem__ if isinstance(passage, Mapping) else lambda key: getattr(passage, key)
        try:
            start, end = (self.origin + timedelta(seconds=float(read(key))) for key in ('start', 'end'))
        except (ValueError, OverflowError):
            return False
        return start <= end and not any(start < until and since < end for since, until in self.spans)


def _unclear(reason: RecordingTextReason) -> NoReturn:
    raise RecordingTextUnclear(reason)


def _document_id(value: Any) -> str:
    if not isinstance(value, str) or not names_a_document(value):
        _unclear(RecordingTextReason.IDENTITY)
    return value


def _rows(value: Any) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(row, Mapping) for row in value):
        _unclear(RecordingTextReason.MARKS)
    return value


def _span(interval: Mapping[str, Any]) -> Span:
    start, end = utc_datetime(interval.get('start')), utc_datetime(interval.get('end'))
    if not start or not end or start >= end:
        _unclear(RecordingTextReason.MARKS)
    return start, end


def corrected_by_owner(client: Any, uid: str, key: str, row: Mapping[str, Any] | None, transaction: Any = None) -> bool:
    """Whether the owner changed words here. A change they took back, or one Omi made alone, doesn't count."""
    if not row or row.get(CORRECTED):
        return bool(row)
    if not row.get('has_transcript_corrections'):
        return False
    from database.review_store import ReviewConflict, ReviewNotFound, require_doc
    from utils.agent_capabilities.transcripts import load_entries

    overlay = row.get('transcript_correction_overlay')
    try:
        entries = (
            load_entries(uid, key, firestore_client=client, transaction=transaction)
            if overlay is None
            else require_doc(uid, overlay)['source']
        )
        return any(entry.get('source') != 'dream' and not entry.get('undone') for entry in entries)
    except (ReviewConflict, ReviewNotFound, ValueError, TypeError, KeyError, AttributeError):
        _unclear(RecordingTextReason.MARKS)


def _gone(key: str, uid: str, row: Mapping[str, Any] | None, mark: Mapping[str, Any] | None) -> bool:
    """Whether a conversation cut from the recording was removed, or nothing explains why it is hidden.

    A delete can be on record before its interval is. No merge, move or repair explains a hidden row
    whose delete hasn't written its marker yet.
    """
    if deleted_by_owner(mark) or is_pre_pairing_quarantined(row):
        return True
    if not row:
        return False
    explained = ('sync_merged_into', 'v3_claims_transferred_to', 'v3_rederive_live_undone')
    foreign = row.get('id', key) != key or row.get('owner_uid', uid) != uid
    return foreign or bool(row.get('deleted') and not any(row.get(name) for name in explained))


def _continuations(client: Any, uid: str, recording_id: str, transaction: Any) -> set[str]:
    """The ids under which the server went on with this recording, deleted conversations included."""
    user = client.collection('users').document(uid)
    found = {
        snapshot.id
        for collection, field in (
            ('conversations', f'external_data.{RECORDING_ORIGIN}'),
            (TOMBSTONES, RECORDING_ORIGIN),
        )
        for snapshot in user.collection(collection)
        .where(filter=FieldFilter(field, '==', recording_id))
        .select([])
        .limit(_MOST_CONTINUATIONS + 1)
        .stream(transaction=transaction, timeout=BATCH_READ_SECONDS)
    }
    # An older mark names no recording. Then only the last continuation can still be found.
    session = user.collection('recording_sessions').document(recording_id)
    latest = session.get(field_paths=['live_continuation'], transaction=transaction, timeout=BATCH_READ_SECONDS)
    pointer = (latest.to_dict() or {}).get('live_continuation')
    if isinstance(pointer, Mapping) and pointer.get('conversation_id'):
        found.add(_document_id(pointer['conversation_id']))
    if len(found) > _MOST_CONTINUATIONS:
        _unclear(RecordingTextReason.MARKS)
    return found - {recording_id}


def removed_speech(client: Any, uid: str, recording_id: str, transaction: Any = None) -> RemovedSpeech:
    """What the owner removed from this recording.

    Raises ``RecordingTextRefused`` when that is all of it, or when it was removed from a conversation in which
    the server went on: that one began at another moment, so nothing tells which of these passages are meant.
    Raises ``RecordingTextUnclear`` when the marks don't tell.
    """
    removed = _removed_from(client, _document_id(uid), _document_id(recording_id), transaction)
    others = _continuations(client, uid, recording_id, transaction)
    try:
        touched = any(_removed_from(client, uid, cid, transaction).spans for cid in others)
    except RecordingTextRefused:
        touched = True
    if touched:
        raise RecordingTextRefused(RecordingTextReason.CONTINUED)
    return removed


def _removed_from(client: Any, uid: str, recording_id: str, transaction: Any) -> RemovedSpeech:
    """What the owner removed under this id, followed through every merge that took its words along.

    Raises ``RecordingTextRefused`` when that is all of it, and ``RecordingTextUnclear`` when nothing tells.
    """
    user = client.collection('users').document(uid)
    conversations, tombstones = user.collection('conversations'), user.collection(TOMBSTONES)

    def read(ids: Iterable[str]) -> dict[str, tuple[Mapping[str, Any] | None, Mapping[str, Any] | None]]:
        pairs = {cid: (conversations.document(cid), tombstones.document(cid)) for cid in ids}
        refs = [ref for pair in pairs.values() for ref in pair]
        found = {
            snapshot.reference.path: snapshot.to_dict() or {}
            for start in range(0, len(refs), _READ_AT_ONCE)
            for snapshot in client.get_all(
                refs[start : start + _READ_AT_ONCE],
                field_paths=_FIELDS,
                transaction=transaction,
                timeout=BATCH_READ_SECONDS,
            )
            if snapshot.exists
        }
        return {cid: (found.get(row.path), found.get(mark.path)) for cid, (row, mark) in pairs.items()}

    def start_of(row: Mapping[str, Any]) -> datetime | None:
        return utc_datetime(row.get('started_at') or row.get('recorded_start'))

    def origin_of(row: Mapping[str, Any]) -> datetime | None:
        """A recording that absorbed others keeps its own start only while it is live, or if it was the first."""
        start, parts = start_of(row), row.get('sync_merged_from')
        if not parts or row.get('sync_live_target') is True or start is None:
            return start
        starts = [start_of(part or {}) for part, _ in read(map(_document_id, parts)).values()]
        return start if all(other and start < other for other in starts) else None

    spans: list[Span] = []
    donors: list[str] = []
    first: Mapping[str, Any] | None = None
    while len(donors) < _MOST_MERGES:
        if recording_id in donors:
            _unclear(RecordingTextReason.MERGE_LOOP)
        row, mark = read([recording_id])[recording_id]
        if deleted_by_owner(mark):
            raise RecordingTextRefused
        pointer = (mark or {}).get('sync_merged_into')
        if row is None:
            if mark is None and not donors:
                return RemovedSpeech()
            # The words are in another recording, and only a pointer can say in which.
            if not pointer:
                _unclear(RecordingTextReason.MERGED_INTO)
            donors.append(recording_id)
            recording_id = _document_id(pointer)
            continue
        if row.get('id', recording_id) != recording_id or row.get('owner_uid', uid) != uid:
            _unclear(RecordingTextReason.IDENTITY)
        target, parts = row.get('sync_merged_into'), row.get('sync_merged_from')
        if parts is not None and not isinstance(parts, list):
            _unclear(RecordingTextReason.MARKS)
        if donors and donors[-1] not in (parts or ()):
            _unclear(RecordingTextReason.MERGED_INTO)
        # The server hides a conversation it made and took back itself. That is not a delete.
        hidden = row.get('deleted') and not target and not row.get('v3_rederive_live_undone')
        erased = row.get('v3_audio_erased') or row.get('v3_audio_purge_pending')
        if hidden or erased or is_pre_pairing_quarantined(row):
            raise RecordingTextRefused
        moved_to = row.get('v3_claims_transferred_to') or target
        if moved_to != target or (target and not row.get('deleted')):
            _unclear(RecordingTextReason.MERGED_INTO)
        if mark is not None and not (pointer and pointer == target):
            _unclear(RecordingTextReason.MERGED_INTO)
        first = row if not donors else first

        claims = _rows(row.get('claims'))
        named = {_document_id(claim.get('conversation_id')) for claim in claims}
        if len(named) > _MOST_CARDS:
            _unclear(RecordingTextReason.MARKS)
        cards = read(named) if named else {}
        gone = {
            cid
            for cid, (card, card_mark) in cards.items()
            if _gone(cid, uid, card, card_mark) or corrected_by_owner(client, uid, cid, card, transaction)
        }
        removed = [*_rows(row.get('deleted_spans')), *_rows(row.get(SEND_BLOCKED))]
        removed += [claim for claim in claims if claim['conversation_id'] in gone]
        if corrected_by_owner(client, uid, recording_id, row, transaction):
            removed.append({'start': start_of(row), 'end': row.get('finished_at')})
        spans += map(_span, removed)
        if not target:
            break
        donors.append(recording_id)
        recording_id = _document_id(target)
    else:
        _unclear(RecordingTextReason.MERGE_DEPTH)
    if not spans:
        return RemovedSpeech()
    origin = origin_of(first) if first is not None else None
    if origin is None:
        _unclear(RecordingTextReason.MERGED_FROM if first is not None else RecordingTextReason.MERGED_INTO)
    return RemovedSpeech(origin, tuple(spans))


def require_untouched(
    client: Any, uid: str, upload: Mapping[str, Any], passages: Callable[[], Iterable[Any]], transaction: Any = None
) -> None:
    """Raise unless the owner removed none of the passages in this new conversation from their recording."""
    external = upload.get('external_data')
    recording_id = external.get('from_segments_client_session_id') if isinstance(external, Mapping) else None
    if recording_id is None:
        return
    removed = removed_speech(client, uid, recording_id, transaction)
    if removed.spans and not all(map(removed.spares, passages())):
        raise RecordingTextRefused
