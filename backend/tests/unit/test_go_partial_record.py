"""Exercise the actual partial coordinator and Firestore fences with synthetic audio."""

import hashlib
import json

import pytest
from prometheus_client import REGISTRY

from config import go_batch
from tests.unit.test_record_partial import NOW, ROW, audio as audio, finish, pending, source as source
from utils.batch_pipeline import go_native_record, go_session, record_partial
from utils.batch_pipeline.go_transport import GoAdmissionRefused, GoAdmissionUnavailable


def observed(outcome):
    return REGISTRY.get_sample_value('omi_batch_pipeline_go_native_record_total', {'outcome': outcome}) or 0


@pytest.fixture
def edge(source, monkeypatch):
    posts = []
    status = {}
    monkeypatch.setenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE', 'on_with_partial')
    monkeypatch.setattr(go_batch, 'production_session_cohort', lambda: True)
    monkeypatch.setattr(go_batch, 'external_session_cohort_contains', lambda uid: True)
    monkeypatch.setattr(go_native_record, 'session_log_configured', lambda: True)
    source[1].rows['batch_pipeline_dev_owners', record_partial.owner_key('synthetic')] = {
        'batch_engine': 'go',
        'batch_engine_epoch': 3,
        'go_batch_external': True,
    }

    def call(method, path, uid, body=None, **kwargs):
        if path.endswith('session-native-ready'):
            return {'version': 1, 'native_record': True, 'partial_record': True}
        if method == 'GET':
            return status or None
        assert body is not None
        wire = json.loads(body)
        posts.append(wire)
        if 'fault' in status:
            raise status.pop('fault')
        keys = wire['chunk_keys']
        handle = 'bp_go_' + (keys[0] if len(keys) == 1 else hashlib.sha256(''.join(keys).encode()).hexdigest())
        return {'version': 1, 'disposition': 'accepted', 'upload_id': handle}

    monkeypatch.setattr(go_session, '_call', call)
    return posts, status


@pytest.mark.parametrize('mode', [None, 'off', 'invalid', 'on', 'on_with_partial'])
def test_external_record_modes(edge, monkeypatch, mode):
    if mode is None:
        monkeypatch.delenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE')
    else:
        monkeypatch.setenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE', mode)
    assert go_batch.external_native_record_candidate('synthetic') == (mode in ('on', 'on_with_partial'))
    assert go_batch.partial_native_record_enabled() == (mode == 'on_with_partial')


async def start(source, audio):
    audio.add(100)
    assert finish(source) == 'partial_finished'
    await audio.drain()
    content = record_partial.page_content(pending(source)['partial_run'])
    await audio.drain()
    return content


def receipt(source, content):
    return source[0].run(lambda tx: tx.get('content', 'synthetic/' + content))


@pytest.mark.parametrize('ambiguous', [True, False])
async def test_partial_page_and_late_uncovered_audio(source, audio, edge, monkeypatch, ambiguous):
    posts, status = edge
    if ambiguous:
        status['fault'] = GoAdmissionUnavailable('timeout')
    content = await start(source, audio)
    assert pending(source).get('go_partial_page') == content
    (wire,) = posts
    assert 'finish' not in wire and 'record_ranges' not in wire
    assert wire['lane'] == 'backfill'
    assert wire['chunks'][0]['meta']['partial_content'] == content
    assert not receipt(source, pending(source)['record_content_id'])
    monkeypatch.setenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE', 'on')
    await audio.drain(NOW + 900)
    assert pending(source)['partial_run']['coverage'] == []
    status.update(
        job_id=receipt(source, content)['job_id'],
        status='completed',
        total_segments=1,
        processed_segments=1,
        successful_segments=1,
        failed_segments=0,
    )
    before = observed('completed')
    await audio.drain()
    await audio.drain()
    assert observed('completed') == before + 1
    assert len(posts) == 1
    job = pending(source)
    assert job['state'] == 'record_pending'
    assert job['partial_run']['coverage'] == [{'start': 1600000, 'end': 1616000}]
    assert source[1].rows[ROW]['record_audio_partial']['applied_generation'] == 1
    audio.add(102)
    monkeypatch.setenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE', 'on_with_partial')
    await audio.drain(NOW + 3601)
    await audio.drain(NOW + 3602)
    assert pending(source)['partial_run']['generation'] == 2
    assert len(posts) == 2 and posts[1]['chunks'][0]['capture_at'] == 102
    assert posts[1]['chunks'][0]['meta']['partial_content'] != content


@pytest.mark.parametrize('mode', ['off', 'refused', 'mixed'])
async def test_python_fallback_keeps_original_indices(source, audio, edge, monkeypatch, mode):
    posts, status = edge
    if mode == 'off':
        monkeypatch.setenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE', 'on')
    elif mode == 'refused':
        status['fault'] = GoAdmissionRefused('refused')
    else:
        audio.add(-201, frames=300 * 16000)
    content = await start(source, audio)
    if mode == 'mixed':
        fence = receipt(source, content)
        status.update(
            job_id=fence['job_id'],
            status='partial_failure',
            total_segments=2,
            processed_segments=2,
            successful_segments=1,
            failed_segments=1,
            failed_page_keys=[fence['page_keys'][1]],
        )
        snapshot = pending(source)
        before = observed('completed_partial')
        await audio.drain()
        await go_native_record.settle_page(source[0], snapshot, NOW)
        assert observed('completed_partial') == before + 1
    if mode != 'off':
        await audio.drain()
    assert len(posts) == int(mode != 'off')
    assert receipt(source, content)['dispatch_protocol'] == 'batch_v1'
    jobs = [
        r
        for path, r in source[1].rows.items()
        if path[0] == 'batch_pipeline_dev_jobs' and not r.get('partial_coordinator')
    ]
    assert [j['segment_id'] for j in jobs] == [record_partial.digest([content, int(mode == 'mixed')])]


async def test_partial_terminal_mismatch_and_stale_status_cannot_release(source, audio, edge):
    from utils.batch_pipeline.go_partial_record import release

    posts, status = edge
    content = await start(source, audio)
    fence = receipt(source, content)
    status.update(
        job_id=fence['job_id'],
        status='completed',
        total_segments=2,
        processed_segments=2,
        successful_segments=2,
        failed_segments=0,
    )
    await audio.drain()
    status.update(total_segments=1, processed_segments=1, successful_segments=1)
    release(source[0], pending(source), content, 'other-claim', NOW, status=status)
    assert pending(source)['go_partial_page'] == content
    assert receipt(source, content) == fence
    assert len(posts) == 1


@pytest.mark.parametrize('race', ['funding', 'parent', 'page', 'generation'])
async def test_partial_claim_rechecks_custody(source, audio, edge, race):
    from utils.batch_pipeline.go_partial_record import Page, valid_claim
    from config.record_audio import require_record_audio_barrier

    audio.add(100)
    assert finish(source) == 'partial_finished'
    await audio.drain()
    job = pending(source)
    run = job['partial_run']
    content = record_partial.page_content(run)
    row = source[1].rows[ROW]
    barrier = require_record_audio_barrier(row)
    page = Page(content, barrier, run)
    store = source[0]

    def valid(tx):
        return valid_claim(tx, tx.get('jobs', job['segment_id']), row, page, content, barrier)

    assert store.run(valid)
    if race == 'generation':
        stale = {**run, 'generation': run['generation'] + 1}
        store.run(lambda tx: tx.put('jobs', job['segment_id'], {**job, 'partial_run': stale}))
        assert not store.run(valid)
        return
    if race == 'funding':
        source[1].rows['users', 'synthetic']['byok'] = {'active': True}
    else:
        key = content if race == 'page' else job['record_content_id']
        store.run(lambda tx: tx.put('content', 'synthetic/' + key, {'engine': 'go', 'job_id': 'prior'}))
    await audio.drain()
    assert not edge[0]
    assert not pending(source).get('go_partial_page')


@pytest.mark.parametrize('outcome', ['silence', 'no_recoverable_speech'])
@pytest.mark.parametrize('partial', [True, False])
def test_silent_fallback_only_replaces_text_with_full_authority(source, monkeypatch, outcome, partial):
    from types import SimpleNamespace

    from utils.batch_pipeline import projection
    from utils.batch_pipeline.live_projection import replace_record

    row = source[1].rows[ROW]
    row['transcript_segments'] = [
        {'id': 'draft', 'text': 'Provisional', 'start': 0, 'end': 1, 'speaker_id': 0, 'is_user': False}
    ]
    projected = []

    def assign(owner, incoming, **kwargs):
        result, _ = replace_record(row, incoming, incoming['_batch_replace_live'])
        projected.append(result['transcript_segments'])

    monkeypatch.setattr(projection.conversations_db, 'assign_sync_conversation', assign)
    projector = object.__new__(projection.Projector)
    projector.store = SimpleNamespace(client=None, mirror_assignment=lambda session: None)
    session = SimpleNamespace(
        entry={'result': {'outcome': outcome}},
        prepare=None,
        validate_plan=None,
        policy=SimpleNamespace(projection_contention=False, projection_timing=None),
    )
    item = SimpleNamespace(capture_at=100, duration_seconds=1, live_receipt_overlap_samples=())
    binding = SimpleNamespace(
        owner_id='synthetic', target_conversation_id='record', data_protection_level='standard', partial_record=partial
    )
    projector.assign_record_silence(item, binding, session)
    assert projected == [row['transcript_segments'] if partial else []]
