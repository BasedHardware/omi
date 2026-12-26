"""The live conversation a held file belongs to: only its state, times and stored-audio spans, never its words."""

from config.capture_retention import RETAINED_AT
from database import conversation_tombstones, legal_holds
from database._client import get_firestore_client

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
)


def read(uid: str, conversation_id: str, *, firestore_client=None) -> dict | None:
    """None when it is gone. A deletion marker counts as gone even while the row still exists."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)
    snapshot = ref.get(field_paths=FIELDS)
    if not snapshot.exists or conversation_tombstones.is_deleted(uid, conversation_id):
        return None
    return snapshot.to_dict() or {}


def on_legal_hold(uid: str) -> bool:
    hold = legal_holds.read_legal_hold(uid)
    return hold is not None and hold['active'] is True
