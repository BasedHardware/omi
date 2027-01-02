"""Read back the exact archived generation before issuing a WAL receipt."""

import base64
import hashlib
import re
from contextlib import nullcontext

from google.api_core.exceptions import NotFound, PreconditionFailed

import google_crc32c

from utils import encryption
from utils.other.raw_audio import WAL_FORMAT, decode_capture, provenance
from utils.other.private_sync_get_metrics import Reader, object_get_reader


def verified_original(bucket, path, uid, entry, expected, protection, existing):
    receipt, _ = _verified_audio(bucket, path, uid, entry, expected, protection, existing)
    return receipt


def _verified_audio(bucket, path, uid, entry, expected, protection, existing):
    pcm = None
    blob = bucket.blob(path)
    blob.reload(timeout=10, retry=None)
    generation = int(blob.generation or 0)
    if generation <= 0 or not blob.size or not blob.crc32c:
        raise ValueError('original requires generation size and checksum')
    if existing is not None and (existing['generation'] != str(generation) or existing['stored_size'] != blob.size):
        raise ValueError('retained original changed')
    if any((blob.metadata or {}).get(key) != value for key, value in expected.items()):
        raise ValueError('original metadata conflict')
    if expected.get('format') == WAL_FORMAT and (blob.size > entry['size'] + 65536 or entry['size'] > 16 * 1024 * 1024):
        raise ValueError('unexpected original size')
    stored = blob.download_as_bytes(if_generation_match=generation, timeout=10, retry=None)
    checksum = base64.b64encode(google_crc32c.value(stored).to_bytes(4, 'big')).decode()
    if len(stored) != int(blob.size) or checksum != blob.crc32c:
        raise ValueError('original stored checksum mismatch')
    plaintext = stored
    if encryption.uses_at_rest_encryption(protection):
        plaintext, consumed = encryption.decrypt_audio_chunk(stored, uid)
        if consumed != len(stored):
            raise ValueError('original ciphertext framing mismatch')
    if len(plaintext) != entry['size'] or hashlib.sha256(plaintext).hexdigest() != entry['sha256']:
        raise ValueError('original plaintext identity mismatch')
    if expected.get('format') == WAL_FORMAT:
        pcm = decode_capture(plaintext, blob.metadata)
        if not pcm or len(pcm) != entry['sample_count'] * 2:
            raise ValueError('incomplete archived recording')
        # A generation-pinned GET can still read a superseded version.
        live = bucket.blob(path)
        live.reload(timeout=10, retry=None)
        if int(live.generation or 0) != generation or live.metadata != blob.metadata:
            raise ValueError('archived generation changed during verification')
    return {
        'file_id': entry['file_id'],
        'name': entry['name'],
        'size': len(plaintext),
        'sha256': entry['sha256'],
        'generation': str(generation),
        'stored_size': len(stored),
        'crc32c': checksum,
        'uri': f'gs://{bucket.name}/{path}#{generation}',
    }, pcm


def _destination(row):
    from utils.other import storage

    uid, cid, key = row['owner_id'], row['conversation_id'], row['file_id']
    (entry,) = row['files']
    destination = row['archive_bucket']
    if (
        not destination
        or destination not in (storage.private_cloud_sync_bucket, storage.canonical_regional_bucket())
        or any(not part or '/' in part or part in {'.', '..'} for part in (uid, cid))
        or not all(re.fullmatch('[0-9a-f]{64}', part) for part in (key, entry['sha256']))
        or row['data_protection_level'] not in ('enhanced', 'standard')
        or not re.fullmatch('[0-9a-f]{32}', row['reservation_id'])
        or entry['codec'] != 'opus'
    ):
        raise ValueError('invalid retained original destination')
    suffix = '.enc' if row['data_protection_level'] == 'enhanced' else ''
    path = f"record-wal/{uid}/{cid}/{key}/{row['reservation_id']}/{entry['sha256']}.bin{suffix}"
    return storage.chunk_source_bucket(destination), path


def retained_original(row, raw=None, authorize=None):
    receipt, _ = _retained_audio(row, raw, authorize)
    return receipt


def retained_pcm(row):
    _, pcm = _retained_audio(row, None, None)
    if not pcm:
        raise ValueError('missing original audio')
    return pcm


@object_get_reader(Reader.SYNC_RECOVERY)
def _retained_audio(row, raw, authorize):
    """Only a live empty slot can become audio. Deleting the slot fences late payload writes."""
    from utils.other import storage

    bucket, path = _destination(row)
    uid, cid = row['owner_id'], row['conversation_id']
    protection = row['data_protection_level']
    encrypted = protection == 'enhanced'
    entry = dict(row['files'][0], file_id=row['file_id'])
    expected = dict(
        custody_schema='audio_custody_v1',
        conversation_id=cid,
        format=WAL_FORMAT,
        wal_file_id=entry['file_id'],
        wal_size=str(entry['size']),
        sha256=entry['sha256'],
        codec='opus',
        sample_rate='16000',
        channels='1',
        encrypted=str(encrypted).lower(),
    )
    existing = row.get('receipt')
    if row['state'] == 'preparing' and raw is not None and authorize is not None:
        payload = encryption.encrypt_audio_chunk(raw, uid) if encrypted else raw
        with storage.owner_storage_write_gate(uid, bucket):
            authorize()
            slot = bucket.blob(path)
            slot.metadata = {'wal_slot': row['reservation_id']}
            options = dict(content_type='application/octet-stream', timeout=10, retry=None)
            try:
                slot.upload_from_string(b'', if_generation_match=0, **options)
            except PreconditionFailed:
                pass
            slot.reload(timeout=10, retry=None)
            if slot.size == 0:
                if (slot.metadata or {}).get('wal_slot') != row['reservation_id'] or int(slot.generation or 0) <= 0:
                    raise ValueError('invalid original slot')
                blob = bucket.blob(path)
                blob.metadata = provenance(raw, expected)
                try:
                    authorize()
                except Exception:
                    # The initial create itself may have arrived after a complete
                    # purge. Remove only this zero-byte generation, never a winner.
                    try:
                        generation = int(slot.generation)
                        bucket.blob(path, generation=generation).delete(
                            if_generation_match=generation, timeout=10, retry=None
                        )
                    except (NotFound, PreconditionFailed):
                        pass
                    raise
                try:
                    blob.upload_from_string(payload, if_generation_match=int(slot.generation), **options)
                except PreconditionFailed:
                    pass  # The winning retry still has to pass complete readback.
    elif row['state'] != 'accepted' or not existing:
        raise ValueError('missing original receipt')
    receipt, pcm = _verified_audio(bucket, path, uid, entry, expected, protection, existing)
    if existing is not None and (receipt != existing or receipt['uri'] != row.get('uri')):
        raise ValueError('retained original receipt changed')
    return receipt, pcm


def discard_original(row):
    """Only the transaction which retired this unique reservation may compensate it."""
    from utils.other import storage

    bucket, path = _destination(row)
    with (
        storage.destructive_operation_gate(row['owner_id'], kind='audio_conversation_deletion')
        if storage.uses_real_gcs_bucket(bucket)
        else nullcontext()
    ):
        if storage.uses_real_gcs_bucket(bucket):
            # Versioned storage retains the superseded empty slot. Sweep this
            # reservation's exact path, including that old generation.
            from utils.batch_pipeline.record_wal_erasure import purge_wal_prefix

            purge_wal_prefix(bucket, path)
            return
        for _ in range(3):
            blob = bucket.blob(path)
            try:
                blob.reload(timeout=10, retry=None)
                generation = int(blob.generation or 0)
                if generation <= 0:
                    raise ValueError('missing generation')
                bucket.blob(path, generation=generation).delete(if_generation_match=generation, timeout=10, retry=None)
            except PreconditionFailed:
                continue
            except NotFound:
                return
        raise RuntimeError('original cleanup incomplete')
