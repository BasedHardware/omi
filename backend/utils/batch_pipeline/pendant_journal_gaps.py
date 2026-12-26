"""Repair only verified gaps between two regional Listen receipts. No producer or recording state is advanced."""

import base64
import binascii
import hashlib
import json
import struct
import time
from datetime import datetime, timezone
from typing import Annotated

from cryptography.exceptions import InvalidTag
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
from database.raw_live_routes import pending_route_ids, reservation_active, route_ref
from utils import encryption
from utils.capture.shared_receipts import ID, ROOT, pack_index
from utils.other import storage
from utils.other.audio_frame_table import FRAME_SCHEMA, MAX_MANIFEST_BYTES, io_timeout, receipt_frames, validate_frames
from utils.other.audio_opus import opus_packet_samples
from utils.other.audio_outbox import AudioReceipt
from utils.other.raw_audio import WAL_FORMAT, CapturePack, provenance
from utils.other.raw_live_source import receipt_bucket

OVERLAPS = Counter('omi_pendant_journal_gap_overlaps_total', 'Gap pieces admitted with up to one second of overlap')
Ordinal = Annotated[int, Field(ge=0, le=2**53 - 1)]
Timestamp = Annotated[float, Field(ge=0, le=360000000000, allow_inf_nan=False)]
SCHEMA = 'audio_custody_v1'
IO = {'timeout': 10, 'retry': None}


class Pending(Exception):
    pass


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
        source_layout='mono',
        clock_source='server_projected',
        gap_domain='server_projected_sample_clock',
        capture_sha256=_digest(raw),
        consent_scope='cloud_audio_storage',
        training_consent_state='unknown',
        consent_state='private_cloud_sync_enabled',
        **pack_index(frames),
    )
    return raw, meta, frames


def _published(client, uid, cid, bucket, path):
    snapshot = route_ref(client, uid, path).get()
    row = snapshot.to_dict() or {}
    if not row:
        return None
    if row.get('bucket') != bucket.name:
        raise HTTPException(409, 'private_bucket_unsupported')
    if (
        row.get('pending_for') == cid
        and row.get('path') == path
        and not row.get('receipt')
        and reservation_active(snapshot)
    ):
        raise Pending
    receipt = row.get('receipt') or {}
    if (
        row.get('published_for') != cid
        or row.get('conversation_id') != cid
        or row.get('path') != path
        or not isinstance(receipt, dict)
        or receipt.get('path') != path
        or receipt.get('bucket') != bucket.name
        or receipt.get('conversation_id') != cid
        or not path.startswith(f'raw-live/{uid}/{cid}/')
    ):
        return None
    return receipt


def _table(bucket, uid, receipt, deadline=None):
    # Regional Listen always pins a custody manifest, even outside the framed rollout.
    try:
        return receipt_frames(bucket, uid, receipt, unframed=True, deadline=deadline)
    except (
        NotFound,
        PreconditionFailed,
        InvalidTag,
        struct.error,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
    ) as exc:
        raise HTTPException(409, 'unverified_receipt') from exc


def _bounds(client, uid, body, bucket):
    before, after = body.before_receipt, body.after_receipt
    for edge in (before, after):
        receipt = _published(client, uid, body.conversation_id, bucket, edge.path)
        if not receipt or receipt.get('generation') != edge.generation:
            raise HTTPException(409, 'unverified_neighbour')
        # The client names the edge. Bind its coordinates to the pinned manifest, including disjoint packs.
        rows, rate = _table(bucket, uid, receipt)
        ordinal = before.end_frame - 1 if edge is before else after.start_frame
        source = dict(capture_root=body.capture_root, clock_epoch=body.clock_epoch, source_frame=ordinal)
        row = next((r for r in rows if r.get('source') == source), None)
        if (
            not row
            or not row['samples']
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


def _hours(start, end):
    hour = int(start // 3600)
    yield hour
    if hour and start % 3600 < 60:
        yield hour - 1
    if end // 3600 > hour or end % 3600 >= 3540 or end % 3600 < 60:
        yield hour + 1


def _overlaps(meta, body):
    # Only contiguous packs advertise this index. Unindexed Listen packs need a full table read.
    try:
        first, count = int(meta['receipt_first']), int(meta['receipt_count'])
        if (meta['receipt_root'], meta['receipt_epoch']) != (body.capture_root, str(body.clock_epoch)):
            return False
    except (KeyError, ValueError, TypeError):
        return True
    return first < body.first_frame + len(body.frames) and first + count > body.first_frame


def _outside_window(meta, receipt, start, end):
    # Never discard an ordinal candidate on clock evidence. Unindexed packs have no
    # such proof. Allow the full accepted skew and never infer a gapped pack's end from samples.
    if 'receipt_root' in meta:
        return False
    try:
        left = float(receipt.get('start', meta.get('capture_start')))
        if left > end + 1:
            return True
        if 'capture_end' in meta:
            right = float(meta['capture_end'])
        elif meta.get('gap_count') == '0':
            right = left + int(receipt['samples']) / int(receipt['sample_rate'])
        else:
            return False
        return left < right < start - 1
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return False


def _matches(body, frames, rows):
    seen = set()
    for row in rows:
        source = row.get('source')
        if not isinstance(source, dict) or (source.get('capture_root'), source.get('clock_epoch')) != (
            body.capture_root,
            body.clock_epoch,
        ):
            continue
        ordinal = source.get('source_frame')
        if type(ordinal) is not int:
            raise HTTPException(409, 'unverified_receipt')
        index = ordinal - body.first_frame
        if not 0 <= index < len(frames):
            continue
        expected = frames[index]
        # Listen and the phone project different clocks. The source ordinal and packet bytes bind custody.
        if index in seen or source != expected['source'] or row.get('sha256') != expected['sha256']:
            raise HTTPException(409, 'frame_conflict')
        seen.add(index)
    return len(seen)


def _check_listen_reservations(client, uid, cid, disjoint, tx=None):
    # Listen reserves before uploading media. An unseen reservation has no safe bounds.
    pending = pending_route_ids(uid, cid, limit=len(disjoint) + 1, transaction=tx, firestore_client=client)
    if pending - disjoint:
        raise Pending


def _lookup(client, uid, body, bucket, path, start, end, frames):
    cid = body.conversation_id
    deadline = time.monotonic() + 10
    prior = None
    partial = {}
    competing_upload = False
    disjoint = set()
    receipt = _published(client, uid, cid, bucket, path)
    if receipt:
        rows, _ = _table(bucket, uid, receipt, deadline)
        if _matches(body, frames, rows) != len(frames):
            raise HTTPException(409, 'frame_conflict')
        prior = _event(body, receipt, rows)
    for hour in _hours(start, end):
        prefix = f'raw-live/{uid}/{cid}/{hour}/0/'
        for blob in bucket.list_blobs(prefix=prefix, page_size=512, timeout=io_timeout(deadline), retry=None):
            meta = blob.metadata or {}
            if blob.name == path:
                # A complete pair can be verified and published via create-only retry. Give a
                # media-only upload until the first purge pass before recovering a stalled writer.
                if not prior:
                    created = getattr(blob, 'time_created', None)
                    if (
                        not created or datetime.now(timezone.utc) - created < session_audio_purge_jobs.PASSES[0]
                    ) and not bucket.blob(path.replace('raw-live/', 'audio-outbox/', 1)).exists(**IO):
                        raise Pending
                continue
            if not _overlaps(meta, body) or _outside_window(meta, {}, start, end):
                disjoint.add(route_ref(client, uid, blob.name).id)
                continue
            receipt = _published(client, uid, cid, bucket, blob.name)
            if not receipt:
                # Avoid creating a competing orphan while a different cut is in flight.
                if meta.get('gap_intake') == 'pendant_journal_v1':
                    competing_upload = True
                continue
            if _outside_window(meta, receipt, start, end):
                continue
            if receipt.get('generation') != str(blob.generation):
                raise HTTPException(409, 'unverified_receipt')
            rows, _ = _table(bucket, uid, receipt, deadline)
            if 'receipt_root' in meta:
                index = pack_index(rows)
                if not index or any(meta.get(key) != str(value) for key, value in index.items()):
                    raise HTTPException(409, 'frame_conflict')
            count = _matches(body, frames, rows)
            if count == len(frames):
                prior = _event(body, receipt, rows)
            elif count:
                partial[blob.name] = _event(body, receipt, rows)
    # Scan every candidate first so a conflicting packet always wins over a partial match.
    if prior:
        return prior, disjoint
    if partial:
        raise HTTPException(409, {'status': 'partial', 'events': list(partial.values())})
    if competing_upload:
        raise Pending
    _check_listen_reservations(client, uid, cid, disjoint)
    return None, disjoint


def _open(user, cid, tx=None):
    row = user.collection('conversations').document(cid).get(transaction=tx).to_dict() or {}
    if (
        row.get('record_lane_owner') != 'batch_live_v1'
        or row.get('status') != 'in_progress'
        or any(row.get(k) for k in ('server_batch_audio_closed', 'deleted', 'discarded', 'is_locked'))
    ):
        raise Closed
    if row.get('private_cloud_sync_enabled') is not True:
        raise BatchPrivacyBlocked('recording_privacy_changed')


def _reuse_manifest(blob, uid, generation, expected):
    # A retry may project a different clock. Reconstruct the expected document on the
    # winning clock and require an exact match, including media generation and all packet hashes.
    raw = blob.download_as_bytes(if_generation_match=generation, **IO)
    try:
        if blob.name.endswith('.enc'):
            raw = encryption.decrypt_audio_file(raw, uid)
        stored = json.loads(raw)
        start = stored['capture']['capture_start']
        wanted = json.loads(expected)
        for i, frame in enumerate(wanted['frames']):
            frame['start'] = start + i * 0.02
        wanted['capture'].update(capture_start=start, capture_end=wanted['frames'][-1]['start'] + 0.02)
        wanted['capture_end_checkpoint'] = wanted['frames'][-1]
        if stored == wanted and _digest(raw) == blob.metadata.get('sha256'):
            validate_frames(stored['frames'], 16000)
            return raw
    except (InvalidTag, ValueError, KeyError, TypeError, OverflowError):
        pass
    raise HTTPException(409, 'custody_digest_mismatch')


def _put(bucket, uid, path, raw, meta):
    encrypted = path.endswith('.enc')
    data = encryption.encrypt_audio_chunk(raw, uid) if encrypted else raw
    manifest = path.startswith('audio-outbox/')
    if manifest and len(data) > MAX_MANIFEST_BYTES:
        raise HTTPException(422, 'manifest_too_large')
    blob = bucket.blob(path)
    blob.metadata = provenance(raw, dict(meta, encrypted=str(encrypted).lower(), gap_intake='pendant_journal_v1'))
    existing = False
    with storage.owner_storage_write_gate(uid, bucket):
        try:
            blob.upload_from_string(data, content_type='application/octet-stream', if_generation_match=0, **IO)
        except PreconditionFailed:
            existing = True
            blob.reload(**IO)
        if not blob.generation:
            raise RuntimeError('missing upload generation')
    generation = int(blob.generation)
    blob.reload(if_generation_match=generation, **IO)
    if manifest and (blob.size is None or blob.size > MAX_MANIFEST_BYTES):
        raise HTTPException(422, 'manifest_too_large')
    if generation <= 0 or not blob.metadata:
        raise HTTPException(409, 'custody_digest_mismatch')
    if blob.metadata.get('sha256') != _digest(raw):
        if not (existing and manifest):
            raise HTTPException(409, 'custody_digest_mismatch')
        raw = _reuse_manifest(blob, uid, generation, raw)
    return str(generation), raw


def _publish(client, uid, bucket, receipt, privacy, protection, disjoint, body):
    cid = receipt['conversation_id']
    user = client.collection('users').document(uid)
    ref = route_ref(client, uid, receipt['path'])
    # Two phones can both see an empty gap before either uploads. Once our own media exists,
    # a strongly consistent list of this source's gap objects must see any competing writer.
    # Identical retries share a path. A different cut must wait for publication or orphan cleanup.
    root = receipt['path'].split('/')[5]
    start = receipt['start']
    for hour in _hours(start, start + len(body.frames) * 0.02):
        prefix = f'raw-live/{uid}/{cid}/{hour}/0/{root}/gap-'
        for blob in bucket.list_blobs(prefix=prefix, **IO):
            if blob.name != receipt['path'] and _overlaps(blob.metadata or {}, body):
                other = _published(client, uid, cid, bucket, blob.name)
                if not other:
                    raise Pending
                if not _outside_window(blob.metadata or {}, other, start, start + len(body.frames) * 0.02):
                    raise HTTPException(409, 'frame_conflict')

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
            snapshot = ref.get(transaction=tx)
            row = snapshot.to_dict()
            if row is not None:
                if row.get('published_for') == cid and row.get('receipt') == receipt:
                    return
                if row.get('pending_for') == cid and not row.get('receipt') and reservation_active(snapshot):
                    raise Pending
                raise HTTPException(409, 'route_conflict')
            _check_listen_reservations(client, uid, cid, disjoint, tx)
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
    prior, disjoint = _lookup(client, uid, body, bucket, path, start, end, frames)
    if prior:
        return prior
    _open(client.collection('users').document(uid), cid)
    meta.update(capture_session_id=root, custody_manifest_path=manifest_path)
    # A retry may already have verified these same immutable generations. Only the fenced
    # purge worker can erase unpublished objects. Failed requests leave their job owed.
    obligation = session_audio_purge_jobs.owe(uid, cid, gap_path=path)
    try:
        generation, _ = _put(bucket, uid, path, raw, meta)
        media = dict(bucket=bucket.name, path=path, generation=generation, sha256=digest)
        payload = json.dumps(
            dict(schema=SCHEMA, media=media, capture=meta, frames=frames, capture_end_checkpoint=frames[-1]),
            sort_keys=True,
            separators=(',', ':'),
            allow_nan=False,
        ).encode()
        manifest_meta = dict(format='audio-custody-manifest-v1', custody_schema=SCHEMA, conversation_id=cid)
        version, stored = _put(bucket, uid, manifest_path, payload, manifest_meta)
        if stored != payload:
            frames = json.loads(stored)['frames']
            start = frames[0]['start']
        receipt = AudioReceipt(
            **media,
            manifest_path=manifest_path,
            manifest_generation=version,
            manifest_sha256=_digest(stored),
            pcm_sha256=None,
            conversation_id=cid,
            start=start,
            samples=len(frames) * 320,
            sample_rate=16000,
        ).to_dict()
        _publish(client, uid, bucket, receipt, privacy, protection, disjoint, body)
    except Exception as error:
        # A lost Commit response may already have transferred custody. An unavailable read leaves the job owed.
        prior = _published(client, uid, cid, bucket, path)
        if prior:
            rows, _ = _table(bucket, uid, prior)
            if _matches(body, frames, rows) != len(frames):
                raise HTTPException(409, 'frame_conflict') from error
            session_audio_purge_jobs.retire(obligation)
            return _event(body, prior, rows)
        raise
    session_audio_purge_jobs.retire(obligation)
    storage.invalidate_pack_index(private, uid, cid)
    return _event(body, receipt, frames)
