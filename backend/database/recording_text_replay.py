"""Whether the text a client kept of a recording may be stored as a new conversation.

A deleted conversation leaves its mark on the recordings it was cut from, and a corrected one on itself.
The kept text knows only the recording, so it would bring back what the owner removed. Every delete and
every correction writes a row that is read here: checked in the transaction that stores the text, none
can slip in between.
"""

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, NoReturn

from google.cloud import firestore

from database._client import run_transactional
from database.conversation_markers import BATCH_READ_SECONDS
from database.conversation_sources import names_a_document
from database.conversation_tombstones import COLLECTION as TOMBSTONES, TAKEN_BACK, deleted_by_owner
from database.recording_cuts import SEND_BLOCKED
from models.pre_pairing_quarantine import PAIRING_READ_FIELDS, is_pre_pairing_quarantined, utc_datetime
from utils.observability.reasons import RecordingTextReason

CORRECTED = 'has_user_transcript_corrections'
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
    'sync_merged_into',
    'sync_merged_from',
    'kept_by_merge',
    TAKEN_BACK,
    'started_at',
    'recorded_start',
    'finished_at',
    CORRECTED,
    'has_transcript_corrections',
    'transcript_correction_overlay',
    *PAIRING_READ_FIELDS,
]
_UPLOAD_FIELDS = ['status', 'deferred', 'external_data', TAKEN_BACK]
_READ_AT_ONCE = 100
_MOST_MERGES = 16
_MOST_CARDS = 500


class RecordingTextRefused(Exception):
    """The owner deleted or corrected words of this recording."""


class RecordingTextUnclear(Exception):
    """The marks are damaged, or they don't tell whose words were deleted."""

    def __init__(self, reason: RecordingTextReason):
        super().__init__(reason)
        self.reason = reason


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


def _times(interval: Mapping[str, Any]) -> tuple[datetime, datetime] | None:
    start, end = utc_datetime(interval.get('start')), utc_datetime(interval.get('end'))
    return (start, end) if start and end and start < end else None


def _overlap(one: Mapping[str, Any], other: Mapping[str, Any]) -> bool | None:
    """Whether two intervals share a moment. None when one of them has no usable times."""
    a, b = _times(one), _times(other)
    return a[0] < b[1] and b[0] < a[1] if a and b else None


def _corrected(client: Any, uid: str, key: str, row: Mapping[str, Any] | None, transaction: Any) -> bool:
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


def _lost(row: Mapping[str, Any] | None) -> bool:
    """A deleted row that no merge, move or repair explains, so its delete hasn't written its marker."""
    explained = ('sync_merged_into', 'v3_claims_transferred_to', 'v3_rederive_live_undone')
    return bool(row and row.get('deleted') and not any(row.get(key) for key in explained))


def require_storable(client: Any, uid: str, recording_id: str, transaction: Any = None) -> None:
    """Return when the owner removed nothing from this recording, else raise one of the two errors above."""
    user = client.collection('users').document(_document_id(uid))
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

    recording_id = _document_id(recording_id)
    # Where the recording's own words lie, once it became a part of another one.
    own: dict[str, Any] | None = None
    donors: list[str] = []
    while len(donors) < _MOST_MERGES:
        if recording_id in donors:
            _unclear(RecordingTextReason.MERGE_LOOP)
        row, mark = read([recording_id])[recording_id]
        if deleted_by_owner(mark):
            raise RecordingTextRefused
        if row is None:
            if mark is None and not donors:
                return
            # The words are in another recording, and only a pointer can say in which.
            if mark is None or not mark.get('sync_merged_into'):
                _unclear(RecordingTextReason.MERGED_INTO)
            own = {} if own is None else own
            donors.append(recording_id)
            recording_id = _document_id(mark['sync_merged_into'])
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

        whole = {'start': row.get('started_at') or row.get('recorded_start'), 'end': row.get('finished_at')}
        claims = _rows(row.get('claims'))
        named = {_document_id(claim.get('conversation_id')) for claim in claims}
        if len(named) > _MOST_CARDS:
            _unclear(RecordingTextReason.MARKS)
        cards = read(named) if named else {}
        # A delete can be on record before its interval is.
        removed = [*_rows(row.get('deleted_spans')), *_rows(row.get(SEND_BLOCKED))]
        removed += [claim for claim in claims if deleted_by_owner(cards[claim['conversation_id']][1])]
        removed += [claim for claim in claims if is_pre_pairing_quarantined(cards[claim['conversation_id']][0])]
        corrected = {cid for cid, (card, _) in cards.items() if _corrected(client, uid, cid, card, transaction)}
        removed += [claim for claim in claims if claim['conversation_id'] in corrected]
        removed += [whole] if _corrected(client, uid, recording_id, row, transaction) else []
        if removed and own is None and parts:
            # Other recordings became a part of this one, and nothing says where it ended before.
            _unclear(RecordingTextReason.MERGED_FROM)
        hits = {own is None or _overlap(interval, own) for interval in removed}
        if True in hits:
            raise RecordingTextRefused
        lost = [claim for claim in claims if _lost(cards[claim['conversation_id']][0])]
        if None in hits or any(own is None or _overlap(claim, own) is not False for claim in lost):
            _unclear(RecordingTextReason.MARKS if own is None else RecordingTextReason.MERGED_INTO)
        if not target:
            return
        # A donor that had absorbed others itself has their times too, so its own are not known.
        own = own if own is not None else {} if parts else whole
        donors.append(recording_id)
        recording_id = _document_id(target)
    _unclear(RecordingTextReason.MERGE_DEPTH)


def require_upload_storable(client: Any, uid: str, upload: Mapping[str, Any], transaction: Any = None) -> None:
    """The same for a conversation made from such a text, until it is shown. From then on it is its owner's to delete."""
    if upload.get('status') not in ('in_progress', 'processing') or upload.get('deferred'):
        return
    external = upload.get('external_data')
    if external is not None and not isinstance(external, Mapping):
        _unclear(RecordingTextReason.IDENTITY)
    recording_id = (external or {}).get('from_segments_client_session_id')
    if recording_id is not None:
        require_storable(client, uid, recording_id, transaction)


def hide_unstorable(client: Any, uid: str, conversation_id: str) -> RecordingTextRefused | RecordingTextUnclear | None:
    """Hide a stored text that nobody was shown yet and that may not be stored any more, and say why.

    One transaction reads the row and the marks, so a conversation that was shown in the meantime stays,
    with every edit its owner made.
    """
    row_ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    @firestore.transactional
    def hide(transaction: Any) -> RecordingTextRefused | RecordingTextUnclear | None:
        row = row_ref.get(field_paths=_UPLOAD_FIELDS, transaction=transaction).to_dict()
        if row and row.get(TAKEN_BACK):
            return RecordingTextRefused()
        try:
            require_upload_storable(client, uid, row or {}, transaction)
        except (RecordingTextRefused, RecordingTextUnclear) as refusal:
            transaction.update(row_ref, {'deleted': True, TAKEN_BACK: True})
            return refusal
        return None

    return run_transactional(client, hide)
