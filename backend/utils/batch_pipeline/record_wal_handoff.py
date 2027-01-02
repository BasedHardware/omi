"""Exact original WAL custody before any decoder or negative coverage memo."""

import hashlib
import math
from pathlib import Path

import logging

from config.batch_pipeline_record_wal_handoff import handoff_enabled
from config.record_wal_identity import MAX_FILES
from database import record_wal_handoff as receipts
from database.record_wal_capacity import CapacityExceeded
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.record_wal_handoff import HandoffConflict
from utils.executors import db_executor, storage_executor, sync_executor, run_blocking
from utils.other.raw_audio import filename_provenance, wal_packets
from utils.other.audio_opus import opus_packet_samples
from utils.other.storage import archive_record_wal_bytes, delete_record_wal_original
from utils.batch_pipeline import record_wal_metrics as metrics
from utils.batch_pipeline import record_wal_settle
from utils.sync.content_id import compute_sync_content_id, sync_content_id_from_claims

logger = logging.getLogger(__name__)
SETTLEMENT_METHOD = 'record_envelope_v2'

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_BUNDLE_BYTES = 160 * 1024 * 1024
MAX_FRAMES = 200000


def _check_header(info):
    codec, rate, channels = info.get('codec'), info.get('sample_rate'), info.get('channels')
    if (
        codec not in {'opus', 'pcm16', 'pcm8'}
        or rate not in {8000, 12000, 16000, 24000, 48000}
        or channels != 1
        or info.get('frame_size') not in {80, 160, 320, 480, 640, 960}
        or not math.isfinite(info.get('capture_start', float('nan')))
        or info['capture_start'] <= 0
    ):
        raise ValueError('unsupported WAL header')


def _inspect_wal(name, raw, info):
    """Packet headers only: nothing is decoded."""
    codec, rate = info['codec'], info['sample_rate']
    frames = 0
    samples = 0
    for packet in wal_packets(raw):
        frames += 1
        if frames > MAX_FRAMES:
            raise ValueError('WAL frame budget exceeded')
        if codec == 'opus':
            count = opus_packet_samples(packet, rate)
            if not 0 < count <= rate * 120 // 1000 or count != info['frame_size']:
                raise ValueError('invalid Opus packet header')
        else:
            width = 2 if codec == 'pcm16' else 1
            if len(packet) % width or len(packet) > info['frame_size'] * width:
                raise ValueError('invalid PCM frame')
            count = len(packet) // width
        samples += count
    if not frames:
        raise ValueError('empty or changed WAL')
    return {
        'name': name,
        'sha256': hashlib.sha256(raw).hexdigest(),
        'size': len(raw),
        'codec': codec,
        'sample_rate': rate,
        'channels': info['channels'],
        'frame_size': info['frame_size'],
        'capture_start': info['capture_start'],
        'frame_count': frames,
        'sample_count': samples,
    }


def inspect_files(paths):
    if not 0 < len(paths) <= MAX_FILES:
        raise ValueError('bounded nonempty WAL bundle required')
    files = []
    total = 0
    unstructured = False
    for path in paths:
        name = Path(path).name
        if len(name.encode()) > 255 or name in {'.', '..'}:
            raise ValueError('invalid WAL name')
        size = Path(path).stat().st_size
        total += size
        if not 0 < size <= MAX_FILE_BYTES or total > MAX_BUNDLE_BYTES:
            raise ValueError('WAL byte budget exceeded')
        info = filename_provenance(path)
        if info['format'] == 'as-captured-file-v1':
            unstructured = True
            continue
        _check_header(info)
        raw = Path(path).read_bytes()
        if len(raw) != size:
            raise ValueError('empty or changed WAL')
        files.append(_inspect_wal(name, raw, info))
    if len({entry['name'] for entry in files}) != len(files):
        raise ValueError('duplicate WAL names')
    # The handoff owns the whole upload or none of it. Other filename layouts
    # can still use the strict decoder and its independent coverage proof.
    return None if unstructured else sorted(files, key=lambda entry: entry['name'])


def retain_original(uid, cid, entry, path, protection, client, namespace, fence):
    raw = Path(path).read_bytes()
    if len(raw) != entry['size'] or hashlib.sha256(raw).hexdigest() != entry['sha256']:
        raise ValueError('WAL changed after inspection')
    receipt = archive_record_wal_bytes(uid, cid, raw, entry, protection)
    try:
        # This check runs in the storage leaf even if the awaiting request is
        # cancelled. A privacy purge racing a late object write cannot miss it.
        receipts.check_fence(client, namespace, fence)
    except BatchPrivacyBlocked:
        delete_record_wal_original(uid, receipt)
        raise
    return receipt


def _check_replay_identity(uid, content_id, paths, files):
    # Reuse exact digests when available. Other layouts need a full file read.
    actual = (
        compute_sync_content_id(uid, paths)
        if files is None
        else sync_content_id_from_claims(uid, ((f['name'], f['sha256']) for f in files))
    )
    if content_id != actual:
        raise HandoffConflict('WAL content identity mismatch')


async def handoff(*, store, uid, cid, paths, source, device, admit_recovery=False, content_id=None, replay_only=False):
    # Even rollback must discover accepted receipts. Identity is server-derived
    # from every basename and original byte, never a caller-supplied content id.
    files = await run_blocking(sync_executor, inspect_files, paths)
    if files is None:
        if replay_only:
            await run_blocking(sync_executor, _check_replay_identity, uid, content_id, paths, files)
        return None
    job_id = await run_blocking(sync_executor, receipts.bundle_id, uid, cid, files)
    old = await run_blocking(db_executor, receipts.read_status, store.client, store.namespace, uid, job_id)
    if old is not None:
        metrics.answers.labels('replayed').inc()
        return old
    if replay_only:
        # Only a distinct, correctly identified bundle can seek independent
        # native coverage after a miss.
        await run_blocking(sync_executor, _check_replay_identity, uid, content_id, paths, files)
        return None
    if not admit_recovery and not handoff_enabled():
        return None
    try:
        fence = await run_blocking(
            db_executor, receipts.begin, store.client, store.namespace, uid, cid, files, source, device
        )
    except CapacityExceeded as error:
        metrics.capacity_refusals.labels(error.scope).inc()
        raise
    if fence['state'] == 'accepted':
        metrics.answers.labels('replayed').inc()
        return await run_blocking(db_executor, receipts.status, fence)
    by_name = {Path(path).name: path for path in paths}
    stored = []
    uploaded = []
    try:
        for entry in fence['files']:
            await run_blocking(db_executor, receipts.check_fence, store.client, store.namespace, fence)
            existing = entry.get('receipt')
            if existing:
                stored.append(existing)
                continue
            receipt = await run_blocking(
                storage_executor,
                retain_original,
                uid,
                cid,
                entry,
                by_name[entry['name']],
                fence['data_protection_level'],
                store.client,
                store.namespace,
                fence,
            )
            stored.append(receipt)
            uploaded.append(receipt)
        accepted = await run_blocking(
            db_executor, receipts.commit, store.client, store.namespace, fence, stored, content_id
        )
    except BatchPrivacyBlocked:
        for receipt in stored:
            await run_blocking(storage_executor, delete_record_wal_original, uid, receipt)
        raise
    except HandoffConflict:
        # A Go fence, retained settlement or superseding request landed between
        # routing and commit. Release this exact-request fence and its capacity
        # reservation; only when that succeeds (we still owned both) delete the
        # generations we just uploaded, so an accepted receipt elsewhere keeps
        # its storage.
        released = await run_blocking(db_executor, receipts.abandon, store.client, store.namespace, fence)
        if released:
            for receipt in uploaded:
                await run_blocking(storage_executor, delete_record_wal_original, uid, receipt)
        raise
    metrics.answers.labels('accepted').inc()
    return await run_blocking(db_executor, receipts.status, accepted)


def _envelope_outcome(paths, jobs, store):
    # Imported here: the decoder and artifact reader are heavy, and phase 1
    # paths that never settle must not touch them.
    from utils.batch_pipeline.artifact_policy import artifacts_for
    from utils.batch_pipeline.capture_decode import decode_units

    verdict = record_wal_settle.envelope_coverage(
        decode_units(paths), jobs, artifacts_for(store), record_wal_settle.read_budget()
    )
    return verdict.outcome, verdict.speech_seconds


async def coverage(paths, jobs, store) -> tuple[str, float]:
    """Phase 2 check, after phase 1 committed the exact originals (contract B29). Never raises.

    Record reads share one per-upload byte, object and time budget; running out
    is ``check_failed``, which holds the files.
    """
    if not jobs:
        return record_wal_settle.NO_RECORD, 0.0
    try:
        return await run_blocking(sync_executor, _envelope_outcome, paths, jobs, store)
    except Exception as error:
        logger.warning('event=record_wal_settle outcome=check_failed exception_type=%s', type(error).__name__)
        return 'check_failed', 0.0


async def settle(*, store, uid, held, outcome, speech_seconds) -> bool:
    """Phase 2. True when this held bundle is settled (now or earlier), so the
    phone may release its copy. False leaves phase 1 custody intact.

    Never raises: the originals are already durable, so a failed settlement
    only leaves them held.
    """
    if held.get('status') == 'completed':
        return True
    if outcome != record_wal_settle.COVERED or held.get('reason_code') != receipts.PENDING_REASON:
        metrics.settlements.labels(outcome).inc()
        logger.info('event=record_wal_settle outcome=held cause=%s', outcome)
        return False
    try:
        await run_blocking(
            db_executor, receipts.settle, store.client, store.namespace, uid, held['job_id'], SETTLEMENT_METHOD
        )
    except Exception as error:
        logger.warning('event=record_wal_settle outcome=write_failed exception_type=%s', type(error).__name__)
        metrics.settlements.labels('write_failed').inc()
        return False
    metrics.settlements.labels(outcome).inc()
    metrics.settled_speech_seconds.inc(speech_seconds)
    logger.info('event=record_wal_settle outcome=settled')
    return True


def recording_frames(uid, content_id, paths):
    """Keep original length headers. The PCM view is only for local speech detection."""
    files = inspect_files(paths)
    if not files or len(files) != 1:
        raise ValueError('expected one bounded WAL')
    _check_replay_identity(uid, content_id, paths, files)
    entry = files[0]
    raw = Path(paths[0]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != entry['sha256']:
        raise ValueError('changed or unsupported WAL')
    return _decode_frames(entry, raw)


def recording_bytes_frames(name, raw, max_seconds):
    """``recording_frames`` for one upload in memory, whose bytes nothing will store. None: over ``max_seconds``."""
    info = filename_provenance(name)
    if info['format'] == 'as-captured-file-v1' or not 0 < len(raw) <= MAX_FILE_BYTES:
        raise ValueError('expected one bounded WAL')
    _check_header(info)
    entry = _inspect_wal(name, raw, info)
    return _decode_frames(entry, raw) if entry['sample_count'] <= max_seconds * entry['sample_rate'] else None


def _decode_frames(entry, raw):
    from utils.other.audio_opus import opus_decoder

    if entry['sample_rate'] != 16000:
        raise ValueError('changed or unsupported WAL')
    if entry['codec'] not in ('opus', 'pcm16'):
        raise ValueError('unsupported codec')
    decoder = opus_decoder(16000, 1) if entry['codec'] == 'opus' else None
    edges, offsets, decoded = [entry['capture_start']], [0], []
    samples = 0
    for packet in wal_packets(raw):
        pcm = decoder.decode(packet, entry['frame_size']) if decoder else packet
        if len(pcm) != 2 * entry['frame_size']:
            raise ValueError('partial frame')
        decoded.append(pcm)
        samples += len(pcm) // 2
        offsets.append(offsets[-1] + 4 + len(packet))
        edges.append(edges[0] + samples / 16000)
    if offsets[-1] != len(raw) or samples != entry['sample_count']:
        raise ValueError('incomplete WAL')
    return entry, raw, offsets, edges, decoded
