"""The live conversation a held file belongs to: only its state, times and stored-audio spans, never its words."""

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config.capture_retention import RETAINED_AT
from database import conversation_tombstones, legal_holds, missing_target_placement_reads
from database._client import get_firestore_client, run_transactional

# Minutes of held files that already left as their own recording. The hold's row is erased once Go has the words.
TAKEN = 'held_minutes_taken'
FIELDS = (
    'record_lane_owner',
    'status',
    'finished_at',
    'deleted',
    'discarded',
    'sync_merged_into',
    'is_locked',
    'processing_deferred',
    'sync_processing_hold',
    'record_audio_closed',
    'record_audio_partial',
    'record_upload_failed',
    'record_upload_sessions',
    'record_upload_revision',
    'audio_files',
    RETAINED_AT,
    'deleted_spans',
    'send_blocked_spans',
    'v3_audio_purge_pending',
    'v3_audio_erased',
    'pre_pairing_quarantined',
    'record_wal_handoff_present',
    TAKEN,
)


def _ref(client: Any, uid: str, conversation_id: str) -> Any:
    return client.collection('users').document(uid).collection('conversations').document(conversation_id)


def read(uid: str, conversation_id: str, *, firestore_client=None, transaction=None) -> dict | None:
    """None when it is gone. A deletion marker counts as gone even while the row still exists."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = _ref(client, uid, conversation_id).get(field_paths=FIELDS, transaction=transaction)
    if not snapshot.exists or conversation_tombstones.is_deleted(uid, conversation_id):
        return None
    return snapshot.to_dict() or {}


# No held file is longer than a few minutes: the live lane cuts them at one, device sync at five.
LONGEST_HOLD_SECONDS = 3600
HOLD_PAGE = 512


def holds_between(uid: str, start: float, end: float) -> dict[str, dict] | None:
    """The owner's held files in any state that touch these times, or None when there are too many to tell."""
    query = (
        get_firestore_client()
        .collection('users')
        .document(uid)
        .collection('stt_cap_holds')
        .where(filter=FieldFilter('started_at', '>=', start - LONGEST_HOLD_SECONDS))
        .where(filter=FieldFilter('started_at', '<=', end))
        .select(['started_at', 'seconds', 'metadata', 'metadata_path'])
        .limit(HOLD_PAGE)
    )
    rows = {doc.id: doc.to_dict() or {} for doc in query.stream()}
    return None if len(rows) >= HOLD_PAGE else rows


def recordings_between(uid: str, start: float, end: float) -> list[dict] | None:
    """The owner's recordings that touch these times, deleted ones included, or None when there are too many to tell.

    A conversation of the v3 builder is left out: it spans gaps in the recordings it was built from.
    """
    first, last = (datetime.fromtimestamp(at, timezone.utc) for at in (start, end))
    rows = missing_target_placement_reads.rows_touching(get_firestore_client(), uid, first, last)
    return None if rows is None else [row for row in rows if not row.get('v3_derived')]


def on_legal_hold(uid: str) -> bool:
    hold = legal_holds.read_legal_hold(uid)
    return hold is not None and hold['active'] is True


def take(uid: str, conversation_id: str, entry: Mapping[str, Any], allowed: Callable[[dict], bool]) -> bool:
    """Note ``entry`` on the conversation if ``allowed`` still says yes to its row. A deletion in between wins."""
    client = get_firestore_client()

    @firestore.transactional
    def commit(tx: Any) -> bool:
        with legal_holds.external_write_fence(uid, firestore_client=client, transaction=tx):
            row = read(uid, conversation_id, firestore_client=client, transaction=tx)
            if row is None or not allowed(row):
                return False
            others = [taken for taken in row.get(TAKEN) or [] if taken['content_id'] != entry['content_id']]
            tx.update(_ref(client, uid, conversation_id), {TAKEN: [*others, dict(entry)]})
            return True

    return run_transactional(client, commit)
