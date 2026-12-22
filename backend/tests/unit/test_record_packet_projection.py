"""Generation, privacy, and final job binding for synthetic regional recordings."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from database import conversation_tombstones, raw_live_routes, users
from database.batch_pipeline_staging import artifact_id
from tests.unit.test_audio_durable_outbox import Bucket, remote  # noqa: F401
from tests.unit.test_batch_pipeline_artifacts import item, setup
from tests.unit.test_batch_pipeline_live import recording as conversation
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from tests.unit.test_listen_packet_projection import capture, enable_packet_qa  # noqa: F401
from utils.batch_pipeline import live, record_packet_projection as projection
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.record_packet_projection import bind_packets
from utils.batch_pipeline.source_audio import MAGIC
from utils.other import storage


@pytest.fixture
def recording(remote, capture, monkeypatch):
    enable_packet_qa(monkeypatch)
    # Model private chunk storage and a separate regional archive.
    private = Bucket()
    private.name = 'synthetic-private'
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', remote.name)
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', private.name)
    monkeypatch.setattr(live, 'private_cloud_sync_bucket', private.name)
    monkeypatch.setattr(users, 'get_user_private_cloud_sync_enabled', lambda uid, **kw: True)
    client = SimpleNamespace(bucket={private.name: private, remote.name: remote}.__getitem__)
    for name, blob in list(remote.blobs.items()):
        blob.metageneration = 1
        if name.startswith('chunks/'):
            private.blobs[name] = remote.blobs.pop(name)
    published = [r.to_dict() for r in reversed([*capture.receipts, *capture.windows.values()])]
    routes = MagicMock(return_value=published)
    monkeypatch.setattr(raw_live_routes, 'committed_receipts', routes)
    store, _, state = setup('standard')
    store.authorize_read = lambda work, *, read_budget: store.authorize(work)
    chunks = [
        dict(path=r['path'], bucket=private.name, generation=r['generation'], timestamp=t)
        for r, t in [(capture.first, 1000.0), (capture.second, 1000.0 + 750 / 16000)]
    ]
    [(start, duration, refs)] = live.retained_record_units(
        'owner', 'record', chunks, client, store.key_for_owner('owner'), record_source_proof=True
    )
    work = replace(item(conversation_id='record'), owner_id='owner', capture_at=start, duration_seconds=duration)
    manifest = dict(owner_id='owner', conversation_id='record', capture_at=start, context={}, references=refs)
    return SimpleNamespace(
        chunks=chunks,
        store=store,
        state=state,
        client=client,
        work=work,
        manifest=manifest,
        routes=routes,
        published=published,
        private=private,
    )


async def test_final_selected_references_bound_without_modifying_selection(recording, capture):
    r = recording
    before = json.dumps(r.manifest)
    result = await bind_packets(r.client, r.store, r.work, r.manifest)
    assert json.dumps(r.manifest) == before
    refs = result['references']
    assert [len(ref['listen_packets_v1']) for ref in refs] == [2, 1]
    for ref, original in zip(refs, r.manifest['references']):
        assert {k: ref[k] for k in original} == original
        assert ref['pusher_window_v1'] == capture.windows[ref['path']].to_dict()
    assert refs[1]['listen_packets_v1'][0]['packet_offset'] == 110
    body = MAGIC + json.dumps(result).encode()
    work = replace(r.work, audio_uri=r.store.stage_audio(r.work, body, record_origin=True))
    assert r.store.load_record_source_table(work)[1] == refs


@pytest.mark.parametrize(
    'change',
    [
        'disabled',
        'private',
        'manifest-owner',
        'manifest-recording',
        'relabelled-chunk',
        'missing-listen',
        'missing-pusher',
        'duplicate',
        'old-writer',
        'tombstone',
        'privacy',
        'revoked',
        'generation',
        'metadata',
        'stream',
        'pusher-media',
        'listen-media',
        'timeout',
        'budget',
    ],
)
async def test_optional_binding_is_all_or_nothing(recording, remote, capture, monkeypatch, change):
    r = recording
    first, last = r.manifest['references']
    if change == 'disabled':
        monkeypatch.delenv('LISTEN_PACKET_PROJECTION_QA_OWNER_SHA256')
    elif change == 'private':
        monkeypatch.delenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED')
    elif change == 'manifest-owner':
        r.manifest['owner_id'] = 'other'
    elif change == 'manifest-recording':
        r.manifest['conversation_id'] = 'other'
    elif change == 'relabelled-chunk':
        before = last['path']
        last['path'] = 'chunks/owner/record/900.000-900.000.batch.bin'
        r.private.blobs[last['path']] = r.private.blobs[before]
    elif change == 'missing-listen':
        r.published.pop(-2)
    elif change == 'missing-pusher':
        r.published.pop(0)
    elif change == 'duplicate':
        r.published.append(r.published[-1])
    elif change == 'old-writer':
        last['metadata'].pop('listen_stream_v1')
    elif change == 'tombstone':
        monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda *a, **kw: True)
    elif change == 'privacy':
        r.state.context = replace(r.state.context, generation=1)
    elif change == 'revoked':
        monkeypatch.setattr(users, 'get_user_private_cloud_sync_enabled', MagicMock(side_effect=[True, False]))
    elif change == 'generation':
        r.private.blob(last['path']).generation += 1
    elif change == 'metadata':
        r.private.blob(last['path']).metageneration += 1
    elif change == 'stream':
        first['metadata']['listen_stream_v1'] = 'f' * 32
    elif change == 'pusher-media':
        remote.blob(capture.windows[last['path']].path).data = b'changed'
    elif change == 'listen-media':
        remote.blob(capture.receipts[-1].path).data = b'changed'
    elif change == 'timeout':
        r.routes.side_effect = TimeoutError()
    elif change == 'budget':
        r.published.extend([r.published[0]] * 65)
    before = json.dumps(r.manifest)
    assert await bind_packets(r.client, r.store, r.work, r.manifest) is r.manifest
    assert json.dumps(r.manifest) == before
    if change in ('disabled', 'private', 'old-writer', 'tombstone', 'privacy'):
        r.routes.assert_not_called()


@pytest.mark.parametrize('stall', ['queued', 'initial', 'final', 'expired'])
async def test_one_deadline_includes_queue_and_both_privacy_checks(recording, monkeypatch, stall):
    r = recording
    before = json.dumps(r.manifest)
    assert projection.PROJECTION_SECONDS == 6
    monkeypatch.setattr(projection, 'PROJECTION_SECONDS', 0.3)
    release = threading.Event()
    budgets = []

    def authorize(work, *, read_budget):
        budgets.append(read_budget)
        if len(budgets) == 2 and stall == 'expired':
            # A worker can finish just as the deadline expires, before the
            # event loop has delivered its cancellation.
            read_budget.deadline = 0
        if (len(budgets), stall) in {(1, 'initial'), (2, 'final')}:
            release.wait(5)
        return r.store.authorize(work)

    r.store.authorize_read = authorize
    with ThreadPoolExecutor(max_workers=1) as executor:
        monkeypatch.setattr(projection, 'db_executor', executor)
        if stall == 'queued':
            executor.submit(release.wait, 5)
        try:
            result = await asyncio.wait_for(bind_packets(r.client, r.store, r.work, r.manifest), timeout=2)
            assert result is r.manifest and json.dumps(result) == before
            assert len(budgets) == {'queued': 0, 'initial': 1, 'final': 2, 'expired': 2}[stall]
            if budgets:
                assert all(budget is budgets[0] for budget in budgets)
                with pytest.raises(ArtifactReadLimit):
                    budgets[0].timeout(1)
            if stall in ('queued', 'initial'):
                r.routes.assert_not_called()
            else:
                assert 0 < r.routes.call_args.kwargs['timeout'] <= 0.3

            # Staging uses its own live authorization even while the optional
            # worker is still blocked. A generation change must still stop it.
            body = MAGIC + json.dumps(result).encode()
            work = replace(r.work, audio_uri=r.store.stage_audio(r.work, body, record_origin=True))
            assert r.store.load_record_source_table(work)[1] == result['references']
            r.state.context = replace(r.state.context, generation=1)
            with pytest.raises(PermissionError):
                r.store.stage_audio(r.work, body, record_origin=True)
        finally:
            release.set()
    assert json.dumps(r.manifest) == before


def test_privacy_rpc_timeouts_use_remaining_projection_budget(monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(users, 'db', db)
    monkeypatch.setattr(conversation_tombstones, 'db', db)
    user = db.collection().document()
    user.get.return_value.to_dict.return_value = {'private_cloud_sync_enabled': True}
    deleted = user.collection().document()
    deleted.get.return_value.exists = False
    budget = ArtifactReadBudget(time.monotonic() + 3, 1, 1)
    assert not conversation_tombstones.is_deleted('owner', 'record', read_budget=budget)
    assert users.get_user_private_cloud_sync_enabled('owner', read_budget=budget)
    for doc in (user, deleted):
        assert 0 < doc.get.call_args.kwargs['timeout'] <= 3
        assert doc.get.call_args.kwargs['retry'] is None
    budget.deadline = 0
    with pytest.raises(ArtifactReadLimit):
        conversation_tombstones.is_deleted('owner', 'record', read_budget=budget)
    with pytest.raises(ArtifactReadLimit):
        users.get_user_private_cloud_sync_enabled('owner', read_budget=budget)
    assert user.get.call_count == deleted.get.call_count == 1


@pytest.mark.parametrize('mode', ['qa', 'disabled', 'go', 'late'])
async def test_admit_same_recording_with_or_without_evidence(recording, monkeypatch, mode):
    r = recording
    monkeypatch.setenv("BATCH_PIPELINE_RECORD_PROTOCOL_READY", "true")
    current = conversation(
        record_audio_closed=True,
        started_at=datetime.fromtimestamp(1000, timezone.utc),
        finished_at=datetime.fromtimestamp(1000.1, timezone.utc),
    )
    store = MemoryStore()
    store.namespace = r.store.namespace
    live.register_recording('owner', current, store=store, now=0)
    content, segment = live.record_identity('owner', 'record')
    store.rows['conversations', 'owner/record'] = current
    store.client = MagicMock()
    store.client.collection().document().collection().document().get().to_dict.return_value = current
    monkeypatch.setattr(live, 'create_storage_client', lambda: r.client)
    monkeypatch.setattr(live, 'list_audio_chunks', lambda *a, **k: r.chunks)
    monkeypatch.setattr(live, 'create_artifact_store', lambda *a: r.store)
    monkeypatch.setattr(live, '_native_record_cohort_contains', AsyncMock(return_value=mode == 'go'))
    monkeypatch.setattr(live.go_native_record, 'route', AsyncMock(return_value=None))
    monkeypatch.setenv('BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED', 'false')
    if mode == 'disabled':
        monkeypatch.delenv('LISTEN_PACKET_PROJECTION_QA_OWNER_SHA256')
    if mode == 'late':
        r.published.pop()

    def register(work, uri, *args, **kwargs):
        store.rows['artifacts', artifact_id(work.segment_id, uri)] = {
            'owner_id': work.owner_id,
            'privacy_generation': 0,
        }

    r.store.register_artifact = register
    result = await live.admit_recording(store, store.rows['jobs', segment], now=1)
    assert result == {'outcome': 'batch', 'job_id': 'bp_' + content}
    job = store.rows['jobs', segment]
    assert job['state'] == 'ready'
    work = replace(r.work, segment_id=segment, audio_uri=job['audio_uri'])
    _, refs = r.store.load_record_source_table(work)
    assert len(refs) == 2
    for ref, original in zip(refs, r.manifest['references']):
        assert ('listen_packets_v1' in ref) == (mode == 'qa')
        assert {k: ref[k] for k in original} == original
    if mode in ('disabled', 'go'):
        r.routes.assert_not_called()
