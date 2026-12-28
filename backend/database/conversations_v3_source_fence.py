"""Inputs a builder may keep when a source revision changes during planning."""

from config.conversations_v3 import SPEECH_LANDED_FIELD
from config.refactor_modes import default_on
from database.conversation_disclosure import UNREAD, UNREAD_LINES
from models.pre_pairing_quarantine import OPENED_FIELD
from utils.conversations.v3 import planner, policy
from utils.conversations.v3.outline import device_sync_landing

# A source recording whose revision moved during a pass may still be committed against when only its
# speech moved (appended segments, audio files, status, pending/manual-end markers). Any change to
# these fields (deletion, merge, privacy, lock, claims, identity) keeps the strict source_changed fence.
SOURCE_FENCE_FIELDS = (
    'recording',
    'deleted',
    policy.OWNER_DELETED,
    'discarded',
    'deleted_spans',
    # A pass that read the lines before a deletion marked them must not store them.
    UNREAD,
    UNREAD_LINES,
    'sync_merged_into',
    'data_protection_level',
    'processing_tier',
    'is_locked',
    'started_at',
    'claims',
    'v3_derived',
    'v3_receipt_file',
    'v3_receipt_run',
    'capture_time_trust',
    OPENED_FIELD,
    'clock',
    'source',
    'client_device_id',
    'sync_live_target',
)


def source_fence(raw):
    row = raw or {}
    fields = SOURCE_FENCE_FIELDS
    if policy.NATIVE_MANUAL_STOP in row or policy.NATIVE_MANUAL_READY in row:
        fields += policy.NATIVE_MANUAL_SOURCE_FIELDS
    return {key: row.get(key) for key in fields}


def speech_moved(recording, current):
    """Permit append races except on exact-input plans, including sealed silent Finish cards."""
    fence = recording.get('_v3_fence')
    return bool(
        fence is not None
        and current
        and not recording.get('_v3_exact_capture_input')
        and not recording.get('_v3_derive')
        and not (recording.get('v3_manual_end') and not recording.get('transcript_segments'))
        and not recording.get('_v3_rederive_live')
        and not recording.get('deleted')
        and not recording.get('sync_merged_into')
        and current.get('recording')
        and source_fence(current) == fence
    )


def locking_sync_sources(key, rows, existing, recordings):
    """A first automatic lock of a sync source must observe the landing that starts its settlement clock."""
    if key != 'builder' or not default_on('CONVERSATIONS_V3_SETTLE_ON_LANDING'):
        return set()
    return {
        rid
        for row in rows
        if not (planner.is_unlocked(row) or row.get('deleted') or row.get('manual_end'))
        and (row['id'] not in existing or planner.is_unlocked(existing[row['id']]))
        for rid in row.get('v3_recording_ids') or ()
        if device_sync_landing(recordings.get(rid, {}))
    }


def sync_landing_changed(planned, current):
    return any(planned.get(k) != current.get(k) for k in (SPEECH_LANDED_FIELD, 'sync_content_revision'))
