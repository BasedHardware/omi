"""Encrypted originals and their owner-scoped readback for recording cuts."""

import hashlib
import json

from database import users as users_db
from utils import encryption
from utils.other import storage
from utils.other.private_sync_get_metrics import Reader, object_get_reader


@object_get_reader(Reader.SYNC_RECOVERY)
def read_recording_part(uid, part):
    blob = storage.get_private_cloud_sync_bucket().blob(part['path'])
    blob.reload(timeout=10, retry=None)
    meta = blob.metadata or {}
    cid = part['id']
    if (
        not part['path'].startswith(f'raw-mobile-batch/{uid}/')
        or meta.get('conversation_id') != cid
        or json.loads(meta.get('conversation_ids', '[]')) != [cid]
        or json.loads(meta.get('final_conversation_ids', '[]')) != [cid]
        or meta.get('encrypted') != 'true'
        or meta.get('sha256') != part['digest']
    ):
        raise ValueError('invalid custody link')
    stored = blob.download_as_bytes(if_generation_match=int(blob.generation), timeout=10, retry=None)
    raw = encryption.decrypt_audio_chunk(stored, uid)[0]
    if hashlib.sha256(raw).hexdigest() != part['digest']:
        raise ValueError('invalid custody readback')
    return raw


def store_recording_part(uid, part, raw):
    cid = part['id']
    links = json.dumps([cid])
    metadata = dict(
        conversation_id=cid,
        conversation_ids=links,
        final_conversation_ids=links,
        conversation_link_scope='sync_job',
        custody_schema='audio_custody_v1',
        consent_state='private_cloud_sync_enabled',
        consent_scope='cloud_audio_storage',
        capture_start=part['start'],
        capture_end=part['end'],
        codec=part['codec'],
        channels=1,
        sample_rate=16000,
        frame_size=part['frame_size'],
        sequence_count=part['frames'],
    )
    if not users_db.get_user_private_cloud_sync_enabled(uid):
        raise ValueError('cloud audio disabled')
    key = storage.archive_capture_bytes(
        uid, raw, 'raw-mobile-batch', part['name'], metadata, data_protection_level='enhanced'
    )
    if key != part['path']:
        raise ValueError('unexpected recording path')
    return read_recording_part(uid, part)
