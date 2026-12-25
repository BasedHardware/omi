"""Repair only verified gaps between two regional Listen receipts. No producer or recording state is advanced."""

import base64
import binascii
import hashlib
import json
import logging
import time
from typing import Annotated

from fastapi import HTTPException
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import firestore
from prometheus_client import Counter
from pydantic import BaseModel, ConfigDict, Field, field_validator

from config.account_cloud_sync import account_cloud_sync_setting
from config.record_wal_storage import raw_live_regional_bucket
from database import conversation_tombstones, legal_holds, session_audio_purge_jobs, users
from database._client import get_firestore_client
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.raw_live_routes import route_ref
from utils import encryption
from utils.capture.shared_receipts import ID, ROOT, ReceiptQuery, candidates, pack_index
from utils.other import storage
from utils.other.audio_frame_table import FRAME_SCHEMA, MAX_MANIFEST_BYTES, receipt_frames, validate_frames
from utils.other.audio_opus import opus_packet_samples
from utils.other.audio_outbox import AudioReceipt
from utils.other.raw_audio import WAL_FORMAT, CapturePack, provenance
from utils.other.raw_live_source import receipt_bucket

logger = logging.getLogger(__name__)
OVERLAPS = Counter('omi_pendant_journal_gap_overlaps_total', 'Gap pieces admitted with up to one second of overlap')
Ordinal = Annotated[int, Field(ge=0, le=2**53 - 1)]
Timestamp = Annotated[float, Field(ge=0, le=360000000000, allow_inf_nan=False)]
SCHEMA = 'audio_custody_v1'
IO = {'timeout': 10, 'retry': None}


class Closed(Exception):
    pass


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Neighbour(Strict):
    path: str = Field(min_length=1, max_length=1024)
    generation: str = Field(pattern=r'^[1-9][0-9]{0,19}$')


class Before(Neighbour):
    end_ts: Timestamp
    end_frame: Ordinal


class After(Neighbour):
    start_ts: Timestamp
    start_frame: Ordinal


class Gap(Strict):
    conversation_id: str = Field(pattern=ID)
    recording_session_id: str = Field(min_length=1, max_length=256, pattern=r'\S')
    capture_root: str = Field(pattern=ROOT)
    clock_epoch: Ordinal
    first_frame: Ordinal
    attempt: int = Field(ge=0, le=2)
    before_receipt: Before
    after_receipt: After
    frames: list[Annotated[str, Field(min_length=1, max_length=1700)]] = Field(min_length=1, max_length=3000)

    @field_validator('attempt', mode='before')
    @classmethod
    def attempts(cls, value):
        if type(value) is int and value >= 3:
            raise HTTPException(429, 'attempts_exhausted')
        return value


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _pack(body, start):
    pack = CapturePack('opus_fs320', 16000, 1)
    frames = []
    total = 0
    for i, encoded in enumerate(body.frames):
        try:
            packet = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise HTTPException(422, 'invalid_base64') from exc
        total += len(packet)
        if (
            total > 1572864
            or not 1 <= len(packet) <= 1275
            or packet[0] & 7
            or opus_packet_samples(packet, 16000) != 320
        ):
            raise HTTPException(422, 'invalid_opus')
        offset = len(pack.data)
        timestamp = start + i * 0.02
        pack.append(packet, body.conversation_id, timestamp, 320)
        frames.append(
            dict(
                sequence=i,
                byte_offset=offset,
                bytes=len(packet) + 4,
                start=timestamp,
                samples=320,
                gap_before=False,
                sha256=_digest(packet),
                source=dict(
                    capture_root=body.capture_root, clock_epoch=body.clock_epoch, source_frame=body.first_frame + i
                ),
            )
        )
    validate_frames(frames, 16000)
    raw, meta = pack.encoded()
    # Both playback readers use the WAL codec name. The pendant profile only restricts packet geometry.
    meta.update(
        codec='opus',
        format=WAL_FORMAT,
        frame_size='320',
        frame_schema=FRAME_SCHEMA,
        custody_schema=SCHEMA,
        channel_index=0,
        consent_state='private_cloud_sync_enabled',
        **pack_index(frames),
    )
    return raw, meta, frames


def _published(client, uid, cid, bucket, path):
    row = route_ref(client, uid, path).get().to_dict() or {}
    if not row:
        return None
    if row.get('bucket') != bucket.name:
        raise HTTPException(409, 'private_bucket_unsupported')
    receipt = row.get('receipt') or {}
    if (
        row.get('published_for') != cid
        or row.get('conversation_id') != cid
        or row.get('path') != path
        or receipt.get('path') != path
        or receipt.get('bucket') != bucket.name
        or receipt.get('conversation_id') != cid
        or not path.startswith(f'raw-live/{uid}/{cid}/')
    ):
        return None
    return receipt


def _bounds(client, uid, body, bucket):
    before, after = body.before_receipt, body.after_receipt
    for edge in (before, after):
        receipt = _published(client, uid, body.conversation_id, bucket, edge.path)
        if not receipt or receipt['generation'] != edge.generation:
            raise HTTPException(409, 'unverified_neighbour')
        # The client names the edge. Bind its coordinates to the pinned manifest, including disjoint packs.
        rows, rate = receipt_frames(bucket, uid, receipt)
        ordinal = before.end_frame - 1 if edge is before else after.start_frame
        source = dict(capture_root=body.capture_root, clock_epoch=body.clock_epoch, source_frame=ordinal)
        row = next((r for r in rows if r.get('source') == source), None)
        if (
            not row
            or abs(
                (row['start'] + row['samples'] / rate - before.end_ts)
                if edge is before
                else (row['start'] - after.start_ts)
            )
            > 0.001
        ):
            raise HTTPException(422, 'unverified_edge')
    if body.first_frame < before.end_frame or body.first_frame + len(body.frames) > after.start_frame:
        raise HTTPException(422, 'outside_gap')
    start = before.end_ts + (body.first_frame - before.end_frame) * 0.02
    end = start + len(body.frames) * 0.02
    if end > after.start_ts + 1:
        raise HTTPException(422, 'outside_gap')
    if end > after.start_ts:
        OVERLAPS.inc()
    return start, end


def _event(body, receipt, frames):
    return dict(
        type='audio_custody',
        recording_session_id=body.recording_session_id,
        capture_root=receipt['path'].split('/')[5],
        channel='0',
        frames=frames,
        receipt=receipt,
    )


def _lookup(client, uid, body, bucket, path, start, end, frames):
    cid = body.conversation_id
    receipt = _published(client, uid, cid, bucket, path)
    if receipt:
        rows, _ = receipt_frames(bucket, uid, receipt)
        return _event(body, receipt, rows)
    hour = int(start // 3600)
    hours = [hour]
    if hour and start % 3600 < 60:
        hours.append(hour - 1)
    if end // 3600 > hour or end % 3600 >= 3540 or end % 3600 < 60:
        hours.append(hour + 1)
    deadline = time.monotonic() + 10
    for h in hours:
        query = ReceiptQuery(
            conversation=cid,
            hour=h,
            root=body.capture_root,
            epoch=body.clock_epoch,
            first=body.first_frame,
            count=len(frames),
        )
        for blob, low, high in candidates(bucket, uid, query, deadline):
            if low > body.first_frame or high < body.first_frame + len(frames):
                continue
            receipt = _published(client, uid, cid, bucket, blob.name)
            if not receipt or receipt['generation'] != str(blob.generation):
                continue
            rows, _ = receipt_frames(bucket, uid, receipt, deadline=deadline)
            offset = body.first_frame - low
            subset = rows[offset : offset + len(frames)]
            if len(subset) == len(frames) and all(
                a.get('source') == b['source'] and a['sha256'] == b['sha256'] for a, b in zip(subset, frames)
            ):
                return _event(body, receipt, rows)
    return None


def _open(user, cid, tx=None):
    row = user.collection('conversations').document(cid).get(transaction=tx).to_dict() or {}
    if row.get('status') != 'in_progress' or any(
        row.get(k) for k in ('server_batch_audio_closed', 'deleted', 'discarded', 'is_locked')
    ):
        raise Closed
    if row.get('private_cloud_sync_enabled') is not True:
        raise BatchPrivacyBlocked('recording_privacy_changed')


def _put(bucket, uid, path, raw, meta, created):
    encrypted = path.endswith('.enc')
    data = encryption.encrypt_audio_chunk(raw, uid) if encrypted else raw
    manifest = path.startswith('audio-outbox/')
    if manifest and len(data) > MAX_MANIFEST_BYTES:
        raise HTTPException(422, 'manifest_too_large')
    blob = bucket.blob(path)
    blob.metadata = provenance(raw, dict(meta, encrypted=str(encrypted).lower(), gap_intake='pendant_journal_v1'))
    with storage.owner_storage_write_gate(uid, bucket):
        try:
            blob.upload_from_string(data, content_type='application/octet-stream', if_generation_match=0, **IO)
        except PreconditionFailed:
            blob.reload(**IO)
        else:
            if not blob.generation:
                raise RuntimeError('missing upload generation')
            created.append((blob, int(blob.generation)))
    generation = int(blob.generation)
    blob.reload(if_generation_match=generation, **IO)
    if generation <= 0 or (blob.metadata or {}).get('sha256') != _digest(raw):
        raise HTTPException(409, 'custody_digest_mismatch')
    if manifest and (blob.size is None or blob.size > MAX_MANIFEST_BYTES):
        raise HTTPException(422, 'manifest_too_large')
    return str(generation)


def _publish(client, uid, bucket, receipt, privacy, protection):
    cid = receipt['conversation_id']
    user = client.collection('users').document(uid)
    ref = route_ref(client, uid, receipt['path'])

    @firestore.transactional
    def commit(tx):
        with legal_holds.external_write_fence(uid, firestore_client=client, transaction=tx):
            if user.collection(conversation_tombstones.COLLECTION).document(cid).get(transaction=tx).exists:
                raise Closed
            assert_batch_write_allowed(
                client, tx, uid, conversation_ids=(cid,), expected_generation=privacy, allow_token_mint=False, live=True
            )
            account = user.get(transaction=tx).to_dict() or {}
            if (
                account_cloud_sync_setting(account) is not True
                or account.get('data_protection_level', 'enhanced') != protection
            ):
                raise BatchPrivacyBlocked('recording_privacy_changed')
            _open(user, cid, tx)
            row = ref.get(transaction=tx).to_dict()
            if row is not None:
                if row.get('published_for') == cid and row.get('receipt') == receipt:
                    return
                raise HTTPException(409, 'route_conflict')
            # A delayed purge of a crashed attempt can finish before this retry acquires the fence.
            # Recheck both current generations while the transaction excludes that purge.
            for prefix in ('', 'manifest_'):
                bucket.blob(receipt[prefix + 'path']).reload(
                    if_generation_match=int(receipt[prefix + 'generation']), **IO
                )
            tx.create(
                ref,
                dict(
                    conversation_id=cid,
                    bucket=receipt['bucket'],
                    path=receipt['path'],
                    published_for=cid,
                    receipt=receipt,
                ),
            )

    commit(client.transaction())


def _cleanup(created):
    for blob, generation in reversed(created):
        try:
            blob.delete(if_generation_match=generation, **IO)
        except NotFound:
            pass
        except Exception:
            logger.warning('journal gap cleanup deferred to session audio purge')
            return False
    return True


def accept(uid, body):
    cid = body.conversation_id
    if not users.get_user_private_cloud_sync_enabled(uid):
        raise HTTPException(403, 'cloud_sync_disabled')
    client = get_firestore_client()
    snapshots = {}
    privacy = assert_batch_write_allowed(
        client, None, uid, conversation_ids=(cid,), allow_token_mint=False, snapshots=snapshots
    )
    target = snapshots.get('conversations', {}).get(cid, {})
    if any(target.get(k) for k in ('deleted', 'discarded', 'is_locked')):
        raise Closed
    if target.get('private_cloud_sync_enabled') is False:
        raise BatchPrivacyBlocked('recording_privacy_changed')
    protection = users.get_data_protection_level(uid)
    if protection not in ('enhanced', 'standard'):
        raise HTTPException(403, 'privacy_blocked')
    regional = raw_live_regional_bucket()
    if not regional:
        raise HTTPException(409, 'private_bucket_unsupported')
    private = storage.get_private_cloud_sync_bucket()
    bucket = receipt_bucket(private, regional)
    start, end = _bounds(client, uid, body, bucket)
    raw, meta, frames = _pack(body, start)
    root = _digest(f'gap-root:{body.capture_root}:{body.clock_epoch}'.encode())[:32]
    digest = _digest(raw)
    suffix = '.enc' if protection == 'enhanced' else ''
    key = f'{uid}/{cid}/{int(start//3600)}/0/{root}/gap-{body.first_frame}/{digest}.bin{suffix}'
    path, manifest_path = f'raw-live/{key}', f'audio-outbox/{key}'
    prior = _lookup(client, uid, body, bucket, path, start, end, frames)
    if prior:
        return prior
    _open(client.collection('users').document(uid), cid)
    meta.update(capture_session_id=root, custody_manifest_path=manifest_path)
    created = []
    obligation = session_audio_purge_jobs.owe(uid, cid, gap_path=path)
    try:
        generation = _put(bucket, uid, path, raw, meta, created)
        media = dict(bucket=bucket.name, path=path, generation=generation, sha256=digest)
        payload = json.dumps(
            dict(schema=SCHEMA, media=media, capture=meta, frames=frames, capture_end_checkpoint=frames[-1]),
            sort_keys=True,
            separators=(',', ':'),
            allow_nan=False,
        ).encode()
        manifest_meta = dict(format='audio-custody-manifest-v1', custody_schema=SCHEMA, conversation_id=cid)
        version = _put(bucket, uid, manifest_path, payload, manifest_meta, created)
        receipt = AudioReceipt(
            **media,
            manifest_path=manifest_path,
            manifest_generation=version,
            manifest_sha256=_digest(payload),
            pcm_sha256=None,
            conversation_id=cid,
            start=start,
            samples=len(frames) * 320,
            sample_rate=16000,
        ).to_dict()
        _publish(client, uid, bucket, receipt, privacy, protection)
    except Exception as error:
        # A lost Commit response may already have transferred custody. An unavailable read leaves the job owed.
        prior = _published(client, uid, cid, bucket, path)
        if prior:
            rows, _ = receipt_frames(bucket, uid, prior)
            session_audio_purge_jobs.retire(obligation)
            return _event(body, prior, rows)
        if isinstance(error, (Closed, BatchPrivacyBlocked, HTTPException)) and _cleanup(created) and len(created) == 2:
            session_audio_purge_jobs.retire(obligation)
        raise
    session_audio_purge_jobs.retire(obligation)
    storage.invalidate_pack_index(private, uid, cid)
    return _event(body, receipt, frames)
