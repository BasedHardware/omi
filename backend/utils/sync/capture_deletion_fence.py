"""Wait on ambiguous deleted recordings before dispatch and again in the assignment transaction."""

from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from tempfile import SpooledTemporaryFile

from prometheus_client import Counter

from config import capture_deletion_control
from database import sync_recording_lineage
from database._client import get_data_plane_firestore_client
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentConflictReason as Reason
from utils.sync.assignment_index import AssignmentIndex
from utils.sync.recording_lineage import load_lineage
from utils.sync.recording_session_target import unix_seconds

_DECISIONS = Counter(
    'omi_capture_deletion_checks',
    'Checks at admission and assignment, including retries',
    ['stage', 'mode', 'reason'],
)


def mode():
    return capture_deletion_control.mode(get_data_plane_firestore_client)


def _reason(uid, row, meta, context):
    target = meta.get('target_conversation_id')
    if not isinstance(target, str) or not target or '/' in target:
        return 'unknown'
    if context is not None and (
        context.get('target_conversation_id') != target
        or context.get('recording_session_id') != meta.get('recording_session_id')
    ):
        return 'mixed'
    client = get_data_plane_firestore_client()
    user = client.collection('users').document(uid)
    markers = user.collection('deleted_conversations')
    if markers.document(target).get(field_paths=['deleted'], timeout=2, retry=None).exists:
        return 'deleted'
    card = sync_recording_lineage.get_recording_id_probe(uid, target, firestore_client=client)
    if not card or card.get('sync_merged_into'):
        return 'unknown'
    if card.get('deleted'):
        return 'deleted'
    # Live holds carry the websocket UUID, not the phone's recording ID.
    external = card.get('external_data') or {}
    session = external.get('recording_session_id')
    origin = external.get('recording_origin_id') or session
    if not session or not isinstance(origin, str) or not origin or '/' in origin:
        return 'unknown'
    if origin != target and markers.document(origin).get(field_paths=['deleted'], timeout=2, retry=None).exists:
        return 'deleted'
    if meta.get('origin') != 'live' and meta.get('recording_session_id') not in (origin, session):
        return 'unknown'
    start = meta['timestamp'] - meta.get('early_capture_offset', 0.0)
    end = start + row['seconds']
    if not 0 < start < end:
        return 'unknown'
    card_start, card_end = unix_seconds(card['started_at']), unix_seconds(card['finished_at'])
    if card_start is None or card_end is None:
        return 'unknown'
    if not card_start <= start < end <= card_end:
        return 'mixed'
    rows, truncated, degraded = load_lineage(
        uid, origin, datetime.fromtimestamp(end, timezone.utc), client, datetime.fromtimestamp(start, timezone.utc)
    )
    if truncated is not None or degraded or not any(item['id'] == target for item in rows):
        return 'unknown'
    for item in rows:
        if item.get('sync_merged_into'):
            return 'mixed'
        other_start, other_end = unix_seconds(item['started_at']), unix_seconds(item['finished_at'])
        if other_start is None or other_end is None:
            return 'unknown'
        if item['id'] != target and other_start < end and other_end > start:
            return 'mixed'
    return _overlap(user, _span(start, row['seconds']), None, AssignmentIndex(None, user))


def pending(uid, row, meta, context=None) -> bool:
    current = mode()
    if current == 'off':
        return False
    try:
        reason = _reason(uid, row, meta, context) if current else 'control_unavailable'
    except Exception:
        reason = 'lookup_failed'
    _DECISIONS.labels('held', current or 'unavailable', reason).inc()
    return current != 'shadow' and reason != 'allow'


def _overlap(user, span, transaction, index):
    # Day buckets survive deletion of the parent. Do not use the normal merge gap here.
    markers = user.collection('deleted_conversations')
    overlaps = 0
    for row in index.read(span):
        if row['started_at'] >= span['finished_at'] or row['finished_at'] <= span['started_at']:
            continue
        overlaps += 1
        if overlaps > 8:
            return 'unknown'
        if markers.document(row['id']).get(transaction=transaction, field_paths=['deleted']).exists:
            return 'deleted'
    return 'allow'


def _span(start, duration):
    return {
        'started_at': datetime.fromtimestamp(start, timezone.utc),
        'finished_at': datetime.fromtimestamp(start + duration, timezone.utc),
    }


def check_assignment(user, transaction, span, *, recording=None) -> None:
    current = mode()
    if current == 'off':
        return
    try:
        if recording:
            span = _span(*recording)
        # Keep shadow reads out of the assignment index's write set.
        reason = (
            _overlap(user, span, transaction, AssignmentIndex(transaction, user)) if current else 'control_unavailable'
        )
    except Exception:
        if current == 'on':
            raise  # Transactional failures must abort and retry.
        reason = 'lookup_failed'
    _DECISIONS.labels('assign', current or 'unavailable', reason).inc()
    if current != 'shadow' and reason != 'allow':
        raise SyncAssignmentConflict('capture deletion pending', subtype=Reason.CAPTURE_DELETION_PENDING)


class CaptureDeletionPending(Exception):
    pass


_MAX_BUNDLE_BYTES = 256 << 20


def guard_upload(uid, units, directory, current):
    """Validate the entire bundle before WAL trimming, language probes, staging or a silence receipt.

    WAL decoding consumes its input. In enforcement mode spool once in the private upload
    directory, without keeping every WAV in RAM. Shadow stays streaming and never spools.
    """
    index = None
    with closing(units), SpooledTemporaryFile(max_size=8 << 20, dir=directory) as spool:
        pending = []
        for unit in units:
            try:
                if index is None:
                    user = get_data_plane_firestore_client().collection('users').document(uid)
                    index = AssignmentIndex(None, user)
                start = getattr(unit, 'stored_capture_at', None)
                if start is None:
                    start = unit.capture_at
                reason = _overlap(user, _span(start, unit.duration_seconds), None, index)
            except Exception:
                reason = 'lookup_failed'
            _DECISIONS.labels('admit', current, reason).inc()
            if current == 'shadow':
                yield unit
                continue
            if reason != 'allow' or len(pending) >= 128 or spool.tell() + len(unit.wav) > _MAX_BUNDLE_BYTES:
                raise CaptureDeletionPending
            pending.append((replace(unit, wav=b''), spool.write(unit.wav)))
        spool.seek(0)
        for unit, size in pending:
            yield replace(unit, wav=spool.read(size))
