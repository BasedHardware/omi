"""Bounded, optional evidence for final Python record slices. Never selects audio."""

import asyncio
import json
import re
import time

from config.audio_archive import derived_audio_bucket
from config.audio_custody import packet_projection
from config.record_wal_storage import raw_live_regional_bucket
from database import conversation_tombstones, raw_live_routes, users
from utils import encryption
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget
from utils.batch_pipeline.artifacts import RESULT_LIMIT
from utils.batch_pipeline.source_audio import validate_reference
from utils.executors import db_executor, run_blocking, storage_executor
from utils.observability.fallback import record_fallback
from utils.other import storage
from utils.other.audio_outbox import AudioReceipt
from utils.other.listen_packet_projection import PacketProjectionWriter
from utils.other.private_sync_get_metrics import Reader, object_get_reader

PROJECTION_SECONDS = 6.0


def _authorize(artifacts, item, budget):
    budget.timeout(PROJECTION_SECONDS)
    if artifacts.authorize_read is None:
        raise PermissionError('budgeted authorization unavailable')
    context = artifacts.authorize_read(item, read_budget=budget)
    budget.timeout(PROJECTION_SECONDS)
    if (
        item.privacy_generation is None
        or context.generation != item.privacy_generation
        or conversation_tombstones.is_deleted(item.owner_id, item.conversation_id, read_budget=budget)
        or users.get_user_private_cloud_sync_enabled(item.owner_id, read_budget=budget) is not True
    ):
        raise PermissionError('packet evidence unavailable')
    budget.timeout(PROJECTION_SECONDS)
    return context


def _published(item, budget):
    # Recompute the RPC timeout after the executor queue wait.
    return raw_live_routes.committed_receipts(item.owner_id, item.conversation_id, limit=65, timeout=budget.timeout(2))


@object_get_reader(Reader.BATCH_SOURCE)
def _bind(client, item, manifest, archive, published, budget):
    budget.timeout(PROJECTION_SECONDS)
    refs = manifest['references']
    uid, cid = item.owner_id, item.conversation_id
    stream = refs[0]['metadata']['listen_stream_v1']
    chunk_bucket = refs[0]['bucket']
    metadata = {}
    for ref in refs:
        validate_reference(ref, uid, cid, {storage.private_cloud_sync_bucket, derived_audio_bucket()})
        original = metadata.setdefault(ref['path'], ref['metadata'])
        if (
            ref['bucket'] != chunk_bucket
            or type(ref['source_metageneration']) is not int
            or ref['source_metageneration'] != 1
            or original != ref['metadata']
            or original['pcm_sha256'] != ref['pcm_sha256']
            or original['record_sample_rate'] != '16000'
            or ref['metadata']['listen_stream_v1'] != stream
        ):
            raise ValueError('unbound chunk metadata')
    # Only a published route supplies a generation. The stream ID and first
    # sequence address the packs, even when several recordings share PCM.
    windows, packs = {}, {}
    if len(published) > 64 or not re.fullmatch('[0-9a-f]{32}', stream):
        raise ValueError('unbounded packet inventory')
    prefix = re.escape(f'raw-live/{uid}/{cid}/')
    for row in published:
        receipt = AudioReceipt(**row)
        if receipt.bucket != archive or receipt.conversation_id != cid or receipt.path in windows:
            raise ValueError('unbound route')
        windows[receipt.path] = receipt
        match = re.fullmatch(prefix + rf'[0-9]+/0/{stream}/([0-9]+)/[0-9a-f]{{64}}\.bin(?:\.enc)?', receipt.path)
        if match:
            first = int(match[1])
            if first in packs:
                raise ValueError('ambiguous Listen sequence')
            packs[first] = receipt

    def download(bucket, path, generation):
        budget.begin()
        blob = client.bucket(bucket).blob(path)
        conditions = dict(if_generation_match=generation, if_metageneration_match=1, retry=None)
        blob.reload(timeout=budget.timeout(2), **conditions)
        if blob.generation != generation or blob.metageneration != 1 or not blob.size:
            raise ValueError('changed source')
        if path in metadata and blob.metadata != metadata[path]:
            raise ValueError('different chunk metadata')
        size = blob.size
        budget.reserve(size)
        raw = blob.download_as_bytes(raw_download=True, timeout=budget.timeout(2), **conditions)
        budget.timeout(PROJECTION_SECONDS)
        if len(raw) != size:
            raise ValueError('changed payload size')
        return encryption.decrypt_audio_file(raw, uid) if path.endswith('.enc') else raw

    def read_chunk(bucket, path, generation):
        pcm = download(bucket, path, generation)
        window = AudioReceipt(**json.loads(metadata[path]['framed_receipt']))
        if windows.get(window.path) != window:
            raise ValueError('unpublished Pusher window')
        return pcm, window

    writer = PacketProjectionWriter(
        uid, stream, archive, chunk_bucket, (packs[k] for k in sorted(packs)), download, read_chunk
    )
    result = []
    projected = None
    for ref in refs:
        if projected is None or ref['path'] != projected.path:
            projected = writer.project(cid, ref['path'], ref['generation'])
        result.append(projected.bind(ref))
    budget.timeout(PROJECTION_SECONDS)
    candidate = dict(manifest, references=result)
    if len(json.dumps(candidate, separators=(',', ':')).encode()) >= RESULT_LIMIT:
        raise ValueError('packet evidence exceeds manifest limit')
    return candidate


async def bind_packets(client, artifacts, item, manifest):
    if not packet_projection(item.owner_id):
        return manifest
    budget = ArtifactReadBudget(time.monotonic() + PROJECTION_SECONDS, 32 * 1024 * 1024, 64)
    archive = raw_live_regional_bucket()
    refs = manifest['references']
    if (
        not archive
        or manifest.get('owner_id') != item.owner_id
        or manifest.get('conversation_id') != item.conversation_id
        or manifest.get('capture_at') != item.capture_at
        or not 0 < len(refs) <= 8
        or not all((ref.get('metadata') or {}).get('listen_stream_v1') for ref in refs)
    ):
        return manifest
    try:
        # Bound the caller even if an SDK ignores its RPC timeout. Workers only
        # read and construct a new manifest, so a late result cannot be staged.
        async with asyncio.timeout(budget.timeout(PROJECTION_SECONDS)):
            context = await run_blocking(db_executor, _authorize, artifacts, item, budget)
            published = await run_blocking(db_executor, _published, item, budget)
            result = await run_blocking(storage_executor, _bind, client, item, manifest, archive, published, budget)
            if context != await run_blocking(db_executor, _authorize, artifacts, item, budget):
                raise PermissionError('packet authorization changed')
            budget.timeout(PROJECTION_SECONDS)
            return result
    except Exception:
        # Evidence is all-or-nothing. Normal staging still independently fences
        # deletion and privacy, including when this optional read was refused.
        record_fallback(
            component='pusher', from_mode='audio_timeline', to_mode='none', reason='other', outcome='degraded'
        )
    return manifest
