"""The router's look at a Go owner's conversation when the phone sent no capture manifest."""

from config.go_batch import sync_target_parity_enabled
from database import conversations as conversations_db
from utils.batch_pipeline.go_session_intake import record_wal_enabled

FIELDS = ['client_device_id', 'record_lane_owner']


def marked_target_snapshot(uid, conversation_id, device, policy) -> dict:
    """One owner-scoped read of a conversation this device recorded and an earlier sync upload marked.

    Phones send a manifest only for fresh uploads, so historical, partial-batch and recovery uploads
    reach intake without a snapshot. Anything but a ``batch_sync_v1`` match returns empty, which keeps
    today's route. This proves nothing about capture time or privacy: it never changes the lane, and
    intake still authorizes the account and the conversation before it decodes or sends audio.
    """
    if not conversation_id or not device or not sync_target_parity_enabled() or not record_wal_enabled(uid, policy):
        return {}
    row = conversations_db.get_conversation_raw_snapshot(uid, conversation_id, field_paths=FIELDS) or {}
    matches = row.get('record_lane_owner') == 'batch_sync_v1' and row.get('client_device_id') == device
    return row if matches else {}
