"""Regression coverage for repeated manifests, retry after publication, and races."""

import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from google.api_core.exceptions import NotFound, PreconditionFailed

from scripts.check_prometheus_gmp_keep import effective_rules
from database import conversation_tombstones
from utils.other import playback_cache as cache
from utils.sync import playback_build as build


@pytest.mark.parametrize('race', [False, True])
def test_write_is_create_only_and_counts_outcome(race):
    blob = Mock()
    blob.exists.return_value = False
    if race:
        blob.upload_from_string.side_effect = PreconditionFailed('another writer won')
    outcome = 'cache_hit' if race else 'generated'
    before = cache.PLAYBACK_WRITES.labels(outcome)._value.get()
    assert cache.write_once(blob, b'mp3') is (not race)
    blob.upload_from_string.assert_called_once_with(b'mp3', content_type='audio/mpeg', if_generation_match=0)
    assert cache.PLAYBACK_WRITES.labels(outcome)._value.get() == before + 1


def test_existing_artifact_is_never_overwritten():
    blob = Mock()
    blob.exists.return_value = True
    assert cache.write_once(blob, b'reencoded') is False
    blob.upload_from_string.assert_not_called()


def test_manifest_precedes_audio_and_recovers_without_firestore_stamp():
    blob = Mock(name='blob')
    blob.name = 'playback/synthetic/conversation-version.mp3'
    blob.exists.return_value = False
    blob.size = 3
    sidecar = blob.bucket.blob.return_value
    sidecar.reload.side_effect = NotFound('not published yet')
    events = []
    sidecar.upload_from_string.side_effect = lambda *a, **kw: events.append('manifest')
    blob.upload_from_string.side_effect = lambda *a, **kw: events.append('audio')
    # Long manifests must not hit GCS's 8 KiB custom metadata ceiling.
    spans = [dict(file_id=str(i), wall_offset=i, artifact_offset=i, len=1) for i in range(1000)]
    cache.write_once(blob, b'mp3', spans=spans)
    assert events == ['manifest', 'audio']
    assert blob.metadata == {'playback_manifest': 'v1'}
    sidecar.reload.side_effect = None
    sidecar.download_as_bytes.return_value = json.dumps(spans).encode()
    assert cache.cached_manifest(blob) == (3, spans)


def test_missing_artifact_returns_cache_miss():
    blob = Mock()
    blob.reload.side_effect = NotFound('expired')
    blob.bucket.blob.return_value.reload.side_effect = NotFound('expired')
    assert cache.cached_manifest(blob) is None


def test_retry_after_upload_does_no_encoding(monkeypatch):
    spans = [dict(file_id='file', wall_offset=0, artifact_offset=0, len=1)]
    monkeypatch.setattr(build, 'get_conversation_playback_manifest', lambda *_: (3, spans))
    encoder, writer = Mock(), Mock()
    monkeypatch.setattr(build, 'build_conversation_playback_artifact', encoder)
    monkeypatch.setattr(build, 'upload_conversation_playback_artifact', writer)
    assert build.ensure_conversation_artifact('synthetic', 'conversation', [], 0, 'version') == (3, spans)
    encoder.assert_not_called()
    writer.assert_not_called()


def test_changed_version_gets_immutable_key_and_strict_source_validation(monkeypatch):
    monkeypatch.setattr(build, 'get_conversation_playback_manifest', lambda *_: None)
    spans = [dict(file_id='file', wall_offset=0, artifact_offset=0, len=1)]
    encoder, writer = Mock(return_value=(b'mp3', spans)), Mock()
    monkeypatch.setattr(build, 'build_conversation_playback_artifact', encoder)
    monkeypatch.setattr(build, 'upload_conversation_playback_artifact', writer)
    files = [dict(id='file', source_fingerprint='source')]
    assert build.ensure_conversation_artifact('synthetic', 'conversation', files, 0, 'version') == (3, spans)
    assert encoder.call_args.kwargs['strict_sources'] is True
    writer.assert_called_once_with('synthetic', 'conversation', b'mp3', 'version', spans=spans)


@pytest.fixture
def route_app(monkeypatch):
    from fastapi import FastAPI
    from routers import sync

    monkeypatch.setattr(conversation_tombstones, "is_deleted", lambda uid, cid: False)
    app = FastAPI()
    app.include_router(sync.router)
    app.dependency_overrides[sync.verify_audio_merge_cloud_tasks_oidc] = lambda: 0
    return app, sync


@pytest.mark.parametrize('schema_version', [1, 2])
def test_audio_merge_deletion_fence_returns_conflict(monkeypatch, route_app, schema_version):
    app, sync = route_app
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    deletion_fence = Mock(return_value=True)
    monkeypatch.setattr(sync, 'account_deletion_blocks_user_work', deletion_fence)
    acquire_lock = Mock()
    monkeypatch.setattr(sync, 'try_acquire_job_run_lock', acquire_lock)
    payload = {'schema_version': schema_version, 'uid': 'synthetic', 'conversation_id': 'conversation'}
    if schema_version == 1:
        payload.update(audio_file_id='file', timestamps=[1000.0])

    response = TestClient(app).post('/v2/audio-merge-jobs/run', json=payload)

    assert response.status_code == 409
    assert response.json() == {'status': 'account_pending_deletion'}
    deletion_fence.assert_called_once_with('synthetic')
    acquire_lock.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'scenario',
    ['metadata', 'chunks', 'window_changed', 'enqueue_failed', 'enqueue_failed_nonfinal', 'expired', 'expired_held'],
)
async def test_v3_merge_waits_for_piece_on_final_attempt(monkeypatch, route_app, scenario):
    from datetime import datetime, timezone

    import httpx
    from database.legal_holds import DestructiveOperationInProgress
    from utils.conversations.v3.audio import playback_piece_scope, playback_snapshot

    app, sync = route_app
    app.dependency_overrides[sync.verify_audio_merge_cloud_tasks_oidc] = lambda: (
        1 if scenario == 'enqueue_failed_nonfinal' else 2
    )
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('PLAYBACK_ON_DEMAND_ENABLED', 'false')
    monkeypatch.setattr(sync, 'account_deletion_blocks_user_work', lambda *_: False)
    monkeypatch.setattr(sync, 'should_skip_background_account_mutation', lambda *_: False)
    monkeypatch.setattr(sync, 'try_acquire_job_run_lock', lambda *_: 'token')
    release, marker, enqueue, upload, stamp = (Mock() for _ in range(5))
    monkeypatch.setattr(sync, 'release_job_run_lock', release)
    monkeypatch.setattr(sync, 'get_sync_tasks_max_attempts', lambda: 3)
    monkeypatch.setattr(sync, 'mark_conversation_playback_unavailable', marker)
    monkeypatch.setattr(sync, 'enqueue_audio_merge_job_deferred', enqueue)
    monkeypatch.setattr(build, 'get_conversation_playback_manifest', lambda *_: None)
    monkeypatch.setattr(build, 'upload_conversation_playback_artifact', upload)
    monkeypatch.setattr(sync.conversations_db, 'update_conversation', stamp)

    source = {'id': 'file', 'chunk_timestamps': [] if scenario == 'metadata' else [1000.0]}
    row = {
        'id': 'conversation',
        'started_at': datetime.fromtimestamp(1000, timezone.utc),
        'audio_files': [source],
        'recording_pieces': [{'recording_id': 'conversation', 'audio_file_id': 'file', 'start': 0, 'end': 1}],
    }
    monkeypatch.setattr(sync.conversations_db, 'get_conversation', lambda *_: row)
    pcm = Mock(side_effect=FileNotFoundError)
    monkeypatch.setattr(sync.sync_playback, '_merge_playback_sources', pcm)
    segment = Mock()
    segment.return_value.export.side_effect = lambda buf, **_: buf.write(b'mp3')
    monkeypatch.setattr(sync.sync_playback, 'AudioSegment', segment)

    fingerprint = playback_snapshot('synthetic', row)['_v3_playback_fingerprint']
    payload = dict(schema_version=2, uid='synthetic', conversation_id='conversation', fingerprint=fingerprint)
    if scenario in {'enqueue_failed', 'enqueue_failed_nonfinal'}:
        enqueue.side_effect = TimeoutError
    if scenario == 'expired_held':
        marker.side_effect = DestructiveOperationInProgress('synthetic destructive operation')

        async def defer_for_destructive_operation(_):
            return sync.JSONResponse(status_code=200, content={'status': 'deferred', 'reason': 'destructive_operation'})

        monkeypatch.setattr(
            sync,
            '_defer_merge_for_destructive_operation',
            defer_for_destructive_operation,
        )
    if scenario in {'expired', 'expired_held'}:
        payload.update(
            piece_readiness_scope=playback_piece_scope(row),
            piece_readiness_deferrals=sync.AUDIO_MERGE_PIECE_READINESS_DEFERRALS_MAX,
        )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        result = await client.post('/v2/audio-merge-jobs/run', json=payload)
        release.assert_called_once_with('audio:conversation:conversation', 'token')
        upload.assert_not_called()
        stamp.assert_not_called()
        if scenario == 'enqueue_failed_nonfinal':
            assert result.status_code == 503 and result.json() == {'status': 'retry'}
            marker.assert_not_called()
            return
        if scenario == 'enqueue_failed':
            assert result.status_code == 200 and result.json() == {'status': 'failed_final'}
            marker.assert_called_once_with('synthetic', 'conversation', fingerprint, 'merge_failed')
            return
        if scenario == 'expired':
            assert result.status_code == 200 and result.json()['reason'] == 'piece_readiness_expired'
            marker.assert_called_once_with('synthetic', 'conversation', fingerprint, 'piece_readiness_expired')
            enqueue.assert_not_called()
            return
        if scenario == 'expired_held':
            assert result.status_code == 200 and result.json() == {
                'status': 'deferred',
                'reason': 'destructive_operation',
            }
            marker.assert_called_once_with('synthetic', 'conversation', fingerprint, 'piece_readiness_expired')
            enqueue.assert_not_called()
            return

        assert result.status_code == 200
        assert result.json() == {'status': 'deferred', 'reason': 'v3_piece_not_ready'}
        marker.assert_not_called()
        replacement, delay = enqueue.call_args.args
        assert replacement['piece_readiness_deferrals'] == 1 and delay == 60
        if scenario == 'window_changed':
            row['recording_pieces'][0]['end'] = 2
            result = await client.post('/v2/audio-merge-jobs/run', json=replacement)
            assert result.status_code == 200 and result.json() == {'status': 'superseded'}
            upload.assert_not_called()
            stamp.assert_not_called()
            return

        source['chunk_timestamps'] = [1000.0]
        pcm.side_effect = None
        pcm.return_value = b'\0' * 32000
        ready_fingerprint = playback_snapshot('synthetic', row)['_v3_playback_fingerprint']
        assert (fingerprint != ready_fingerprint) == (scenario == 'metadata')
        result = await client.post('/v2/audio-merge-jobs/run', json=replacement)

    assert result.status_code == 200 and result.json() == {'status': 'done'}
    assert upload.call_args.args == ('synthetic', 'conversation', b'mp3', ready_fingerprint)
    assert stamp.call_args.args[2]['conversation_audio']['audio_files_fingerprint'] == ready_fingerprint
    assert stamp.call_args.args[2]['conversation_audio']['captured_duration'] == 1.0
    assert enqueue.call_count == 1
    marker.assert_not_called()


@pytest.mark.parametrize('demand', [False, True])
@pytest.mark.asyncio
async def test_locked_obsolete_job_is_consumed_but_current_job_keeps_retrying(monkeypatch, route_app, demand):
    import httpx
    from utils.sync.playback import conversation_merge_fingerprint

    app, sync = route_app
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('PLAYBACK_ON_DEMAND_ENABLED', 'true' if demand else 'false')
    monkeypatch.setattr(sync, 'account_deletion_blocks_user_work', lambda *_: False)
    monkeypatch.setattr(sync, 'try_acquire_job_run_lock', lambda *_: None)
    row = dict(started_at=1000.0, audio_files=[dict(id='current', chunk_timestamps=[1000.0])])
    read = Mock(return_value=row)
    monkeypatch.setattr(build.conversations_db, 'get_conversation_raw_snapshot', read)
    release, encode, stamp = Mock(), Mock(), Mock()
    monkeypatch.setattr(sync, 'release_job_run_lock', release)
    monkeypatch.setattr(build, 'ensure_conversation_artifact', encode)
    monkeypatch.setattr(sync.conversations_db, 'update_conversation', stamp)
    payload = dict(schema_version=2, uid='synthetic', conversation_id='conversation', on_demand=demand)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        for _ in range(3):
            result = await client.post('/v2/audio-merge-jobs/run', json={**payload, 'fingerprint': 'obsolete'})
            assert result.status_code == 200 and result.json() == {'status': 'superseded'}
        result = await client.post(
            '/v2/audio-merge-jobs/run',
            json={**payload, 'fingerprint': conversation_merge_fingerprint(row, demand=demand)},
        )
        assert result.status_code == 409 and result.json() == {'status': 'locked'}
    assert read.call_args.kwargs['field_paths'] == [
        'audio_files',
        'started_at',
        'created_at',
        'deleted',
        'recording_pieces',
    ]
    assert read.call_args.kwargs['timeout'] == 1.0
    for work in (release, encode, stamp):
        work.assert_not_called()


@pytest.mark.parametrize('row', [None, {}, {'deleted': True}, {'audio_files': []}, {'audio_files': [None]}])
def test_locked_job_with_uncertain_source_retries(monkeypatch, row):
    monkeypatch.setattr(build.conversations_db, 'get_conversation_raw_snapshot', Mock(return_value=row))
    assert not build.superseded_while_locked(dict(uid='synthetic', conversation_id='conversation', fingerprint='old'))


def test_locked_job_read_failure_and_missing_fingerprint_retry(monkeypatch):
    read = Mock(side_effect=RuntimeError('synthetic read failure'))
    monkeypatch.setattr(build.conversations_db, 'get_conversation_raw_snapshot', read)
    assert not build.superseded_while_locked(dict(uid='synthetic', conversation_id='conversation', fingerprint='old'))
    read.assert_called_once()
    read.reset_mock()
    for fingerprint in (None, '', 1):
        assert not build.superseded_while_locked(dict(fingerprint=fingerprint))
    read.assert_not_called()


@pytest.mark.asyncio
async def test_http_retry_after_stamp_failure_reuses_published_audio(monkeypatch, route_app):
    import httpx
    from utils.other import storage

    app, sync = route_app

    row = dict(started_at=1000.0, audio_files=[dict(id='part', chunk_timestamps=[1000.0])])
    fingerprint = storage.compute_audio_files_fingerprint(row['audio_files'])
    published = {}
    encoder = Mock(return_value=(b'mp3', [dict(file_id='part', wall_offset=0, artifact_offset=0, len=1)]))
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('PLAYBACK_ON_DEMAND_ENABLED', 'false')
    monkeypatch.setattr(build, 'build_conversation_playback_artifact', encoder)
    monkeypatch.setattr(build, 'get_conversation_playback_manifest', lambda u, c, fp: published.get(fp))

    def publish(u, c, data, fp, *, spans):
        assert fp not in published
        published[fp] = len(data), spans

    monkeypatch.setattr(build, 'upload_conversation_playback_artifact', publish)
    monkeypatch.setattr(sync, 'try_acquire_job_run_lock', lambda *_: 'token')
    monkeypatch.setattr(sync, 'release_job_run_lock', lambda *_: None)
    monkeypatch.setattr(sync, 'should_skip_background_account_mutation', lambda *_: False)
    monkeypatch.setattr(sync.conversations_db, 'get_conversation', lambda *_: row)
    monkeypatch.setattr(sync, 'get_conversation_playback_signed_url', lambda *a, **kw: 'cached')
    commits = []

    def stamp(u, c, data):
        commits.append(data)
        if len(commits) == 1:
            raise RuntimeError('synthetic transient stamp failure')
        row.update(data)
        return True

    monkeypatch.setattr(sync.conversations_db, 'update_conversation', stamp)
    payload = dict(schema_version=2, uid='synthetic', conversation_id='conversation', fingerprint=fingerprint)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url='http://test'
    ) as client:
        assert (await client.post('/v2/audio-merge-jobs/run', json=payload)).status_code == 500
        result = await client.post('/v2/audio-merge-jobs/run', json=payload)
        assert result.status_code == 200 and result.json()['status'] == 'done'
        assert (await client.post('/v2/audio-merge-jobs/run', json=payload)).json()['status'] == 'exists'
    assert len(published) == 1 and len(commits) == 2
    encoder.assert_called_once()
    assert row['conversation_audio_artifact_fingerprint'] in published

    # The pre-fix reader has no private artifact-key field. Its existing
    # source-identity stamp path must still locate the published immutable MP3.
    legacy_row = {key: value for key, value in row.items() if key != 'conversation_audio_artifact_fingerprint'}
    lookup = Mock(return_value='cached')
    monkeypatch.setattr(sync.sync_playback, 'get_conversation_playback_signed_url', lookup)
    monkeypatch.setattr(sync.sync_playback, 'get_conversation_playback_unavailable_fingerprint', lambda *_: None)
    monkeypatch.setattr(sync.sync_playback, 'enqueue_conversation_artifact_build', Mock())
    result = sync.sync_playback._conversation_audio_urls_entry(
        'synthetic', 'conversation', row['audio_files'], legacy_row
    )
    assert result['status'] == 'cached'
    lookup.assert_called_once_with(
        'synthetic', 'conversation', fingerprint=row['conversation_audio']['audio_files_fingerprint']
    )


def test_timeline_origin_change_invalidates_immutable_playback(monkeypatch):
    from utils.other import storage
    from utils.sync import playback

    monkeypatch.setenv('PLAYBACK_ON_DEMAND_ENABLED', 'false')
    files = [dict(id='part', chunk_timestamps=[1000.0])]
    row = dict(
        started_at=1000.0,
        conversation_audio=dict(
            audio_files_fingerprint=storage.compute_audio_files_fingerprint(files),
        ),
    )
    row['conversation_audio_artifact_fingerprint'] = storage.compute_audio_files_fingerprint(
        files, origin=1000.0, source_identity=True
    )
    row['started_at'] = 990.0
    lookup, enqueue = Mock(return_value='stale-url'), Mock()
    monkeypatch.setattr(playback, 'get_conversation_playback_signed_url', lookup)
    monkeypatch.setattr(playback, 'get_conversation_playback_unavailable_fingerprint', lambda *_: None)
    monkeypatch.setattr(playback, 'enqueue_conversation_artifact_build', enqueue)
    assert playback._conversation_audio_urls_entry('synthetic', 'conversation', files, row)['status'] == 'pending'
    lookup.assert_not_called()
    enqueue.assert_called_once()


@pytest.mark.parametrize(
    'reason', ['merge_failed', 'piece_readiness_expired', 'chunks_missing', 'empty_audio', 'source_changed']
)
@pytest.mark.parametrize('conversation', [False, True])
def test_only_old_failed_merges_get_one_generation_scoped_retry(monkeypatch, reason, conversation):
    from datetime import datetime, timezone
    from utils.other import storage

    monkeypatch.delenv('PLAYBACK_MANIFEST_RECOVERY_ENABLED', raising=False)
    blob = Mock(generation=123, updated=datetime.fromtimestamp(1000, timezone.utc))
    blob.download_as_bytes.return_value = (f'fp:{reason}' if conversation else reason).encode()
    monkeypatch.setattr(storage, '_playback_unavailable_blob', lambda *_: blob)
    monkeypatch.setattr(storage, '_conversation_playback_unavailable_blob', lambda *_: blob)
    clock = [1899]
    monkeypatch.setattr(storage.time, 'time', lambda: clock[0])
    args = ('u', 'c') if conversation else ('u', 'c', 'file')
    kwargs = {'fingerprint': 'fp'} if conversation else {}
    assert storage.get_playback_failure_retry_epoch(*args, **kwargs) is None
    blob.download_as_bytes.assert_not_called()
    clock[0] = 1900
    token = storage.get_playback_failure_retry_epoch(*args, **kwargs)
    # Readiness expiry is transient (pieces can land later), but only conversation markers carry it.
    retryable = reason == 'merge_failed' or (conversation and reason == 'piece_readiness_expired')
    assert token == ('mf123' if retryable else None)
    blob.download_as_bytes.assert_called_once_with(if_generation_match=123)
    monkeypatch.setenv('PLAYBACK_MANIFEST_RECOVERY_ENABLED', 'false')
    blob.reload.reset_mock()
    assert storage.get_playback_failure_retry_epoch(*args, **kwargs) is None
    blob.reload.assert_not_called()


def test_readiness_expiry_retry_is_scoped_to_the_current_fingerprint(monkeypatch):
    from datetime import datetime, timezone
    from utils.other import storage

    blob = Mock(generation=7, updated=datetime.fromtimestamp(1000, timezone.utc))
    blob.download_as_bytes.return_value = b'old-fp:piece_readiness_expired'
    monkeypatch.setattr(storage, '_conversation_playback_unavailable_blob', lambda *_: blob)
    monkeypatch.setattr(storage.time, 'time', lambda: 1900)
    assert storage.get_playback_failure_retry_epoch('u', 'c', fingerprint='new-fp') is None
    assert storage.get_playback_failure_retry_epoch('u', 'c', fingerprint='old-fp') == 'mf7'


@pytest.mark.parametrize('failure', [NotFound('expired'), PreconditionFailed('marker replaced')])
def test_failure_marker_races_never_open_a_retry(monkeypatch, failure):
    from datetime import datetime, timezone
    from utils.other import storage

    blob = Mock(generation=123, updated=datetime.fromtimestamp(1000, timezone.utc))
    monkeypatch.setattr(storage, '_playback_unavailable_blob', lambda *_: blob)
    monkeypatch.setattr(storage.time, 'time', lambda: 1900)
    blob.download_as_bytes.side_effect = failure
    assert storage.get_playback_failure_retry_epoch('u', 'c', 'file') is None


@pytest.mark.parametrize('on_demand', [False, True])
def test_230_failed_files_reenqueue_once_per_marker_even_across_hour_boundary(monkeypatch, on_demand):
    from utils.other import storage
    from utils.sync import playback
    from utils import cloud_tasks

    monkeypatch.setenv('PLAYBACK_ON_DEMAND_ENABLED', str(on_demand).lower())
    files = [dict(id=f'file-{i}', chunk_timestamps=[1000.0 + i * 100], duration=1) for i in range(230)]
    fp = storage.compute_audio_files_fingerprint(files, **({'origin': None} if on_demand else {}))
    monkeypatch.setattr(playback, 'get_playback_artifact_signed_url', lambda *_: None)
    monkeypatch.setattr(playback, 'get_merged_audio_signed_url', lambda *_: None)
    monkeypatch.setattr(playback, 'is_playback_unavailable', lambda *_: True)
    monkeypatch.setattr(playback, 'get_conversation_playback_unavailable_fingerprint', lambda *_: fp)
    monkeypatch.setattr(playback, 'get_playback_failure_retry_epoch', lambda *a, **kw: 'mf123')
    monkeypatch.setattr(playback, 'enqueue_conversation_audio_merge', storage.enqueue_conversation_audio_merge)
    monkeypatch.setattr(playback, 'enqueue_conversation_artifact_build', storage.enqueue_conversation_artifact_build)
    tasks = {}

    def enqueue(payload):
        tasks.setdefault(cloud_tasks._audio_merge_task_id(payload), payload)

    monkeypatch.setattr(storage, 'enqueue_audio_merge_job', enqueue)
    clock = [3599]
    monkeypatch.setattr(storage.time, 'time', lambda: clock[0])
    first = playback._get_audio_urls_via_artifacts('u', 'c', files)
    assert len(tasks) == 231  # 230 immutable part tasks + one conversation task.
    assert all(af['status'] == 'pending' for af in first['audio_files'])
    assert first['conversation_audio']['status'] == 'pending'
    assert all(name.endswith('-rmf123') for name in tasks)
    assert all('_playback_retry_epoch' not in af for af in files)
    clock[0] = 3601
    playback._get_audio_urls_via_artifacts('u', 'c', files)
    assert len(tasks) == 231


def test_download_access_uses_failure_generation_and_returns_to_polling(monkeypatch):
    from utils.sync import playback

    monkeypatch.setattr(playback, 'download_playback_artifact', lambda *_: None)
    monkeypatch.setattr(playback, 'get_merged_audio_signed_url', lambda *_: None)
    monkeypatch.setattr(playback, 'is_playback_unavailable', lambda *_: True)
    monkeypatch.setattr(playback, 'get_playback_failure_retry_epoch', lambda *_: 'mf123')
    enqueue = Mock()
    monkeypatch.setattr(playback, 'enqueue_conversation_audio_merge', enqueue)
    af = dict(id='file', chunk_timestamps=[1000])
    assert playback._get_artifact_download_payload('u', 'c', 'file', af) is None
    enqueue.assert_called_once_with('u', 'c', [{**af, '_playback_retry_epoch': 'mf123'}], caller='sync_download')


@pytest.mark.asyncio
@pytest.mark.parametrize('schema', [1, 2])
@pytest.mark.parametrize('when', ['before', 'during'])
async def test_changed_source_is_terminal_without_publishing_or_burning_attempts(monkeypatch, route_app, schema, when):
    from copy import deepcopy
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from utils.other import storage
    from utils.other.playback_identity import source_fingerprint

    _, sync = route_app
    monkeypatch.setenv('PLAYBACK_ON_DEMAND_ENABLED', 'false')
    source = [dict(path='chunks/u/c/1000.000.bin', timestamp=1000.0, generation='7', size=32)]
    files = [dict(id='file', chunk_timestamps=[1000.0], source_fingerprint=source_fingerprint(source))]
    row = dict(started_at=1000.0, audio_files=files)
    payload = dict(schema_version=schema, uid='u', conversation_id='c')
    if schema == 1:
        payload.update(audio_file_id='file', timestamps=[1000.0], source_fingerprint=files[0]['source_fingerprint'])
    else:
        payload['fingerprint'] = storage.compute_audio_files_fingerprint(files)
    changed = deepcopy(source)
    changed[0]['generation'] = 'replacement'
    listing = Mock(side_effect=[source, changed] if when == 'during' else [changed])
    monkeypatch.setattr(sync.sync_playback, 'list_audio_chunks', listing)
    download = Mock(return_value=b'\0' * 32)
    monkeypatch.setattr(sync.sync_playback, 'download_audio_chunks_and_merge', download)
    monkeypatch.setattr(sync, 'try_acquire_job_run_lock', lambda *_: 'token')
    monkeypatch.setattr(sync, 'release_job_run_lock', lambda *_: None)
    monkeypatch.setattr(sync, 'should_skip_background_account_mutation', lambda *_: False)
    monkeypatch.setattr(sync.conversations_db, 'get_conversation', lambda *_: row)
    monkeypatch.setattr(sync, 'get_playback_artifact_signed_url', lambda *_: None)
    monkeypatch.setattr(sync.playback_build, 'get_conversation_playback_manifest', lambda *_: None)
    file_upload, conversation_upload = Mock(), Mock()
    monkeypatch.setattr(sync, 'upload_playback_artifact', file_upload)
    monkeypatch.setattr(sync.playback_build, 'upload_conversation_playback_artifact', conversation_upload)
    file_marker, conversation_marker = Mock(), Mock()
    monkeypatch.setattr(sync, 'mark_playback_unavailable', file_marker)
    monkeypatch.setattr(sync, 'mark_conversation_playback_unavailable', conversation_marker)
    result = await sync.run_audio_merge_job(SimpleNamespace(json=AsyncMock(return_value=payload)), 0)
    assert result.status_code == 200 and b'source_manifest_changed' in result.body
    (file_marker if schema == 1 else conversation_marker).assert_called_once()
    assert (file_marker if schema == 1 else conversation_marker).call_args.args[-1] == 'source_changed'
    assert download.call_count == (1 if when == 'during' else 0)
    file_upload.assert_not_called()
    conversation_upload.assert_not_called()


def test_playback_write_metric_survives_sync_export_filter():
    import re
    from pathlib import Path
    import yaml

    config = yaml.safe_load((Path(__file__).parents[2] / 'deploy/cloud_run_gmp_sync.yaml').read_text())
    keep = next(
        rule['regex']
        for rule in effective_rules(config['spec']['endpoints'][0]['metricRelabeling'])
        if rule['action'] == 'keep'
    )
    assert re.fullmatch(keep, cache.PLAYBACK_WRITES._name + '_total')
    assert cache.PLAYBACK_WRITES._labelnames == ('outcome',)


class _Bucket:
    """GCS fake with immutable generation snapshots and real precondition checks."""

    def __init__(self):
        self.objects = {}
        self.serial = 0
        self.deletes = []

    def blob(self, name):
        return _Blob(self, name)

    def put(self, name, data, metadata=None):
        self.serial += 1
        self.objects[name] = (self.serial, data, metadata)


class _Blob:
    def __init__(self, bucket, name):
        self.bucket, self.name = bucket, name
        self.generation, self.metadata, self.size = None, None, None

    def exists(self):
        return self.name in self.bucket.objects

    def reload(self):
        if not self.exists():
            raise NotFound('missing')
        self.generation, data, self.metadata = self.bucket.objects[self.name]
        self.size = len(data)

    def _check(self, generation):
        if not self.exists():
            raise NotFound('missing')
        if self.bucket.objects[self.name][0] != generation:
            raise PreconditionFailed('generation changed')

    def download_as_bytes(self, *, if_generation_match):
        self._check(if_generation_match)
        return self.bucket.objects[self.name][1]

    def delete(self, *, if_generation_match):
        self._check(if_generation_match)
        self.bucket.deletes.append((self.name, if_generation_match))
        del self.bucket.objects[self.name]

    def upload_from_string(self, data, *, content_type, if_generation_match):
        assert if_generation_match == 0
        if self.exists():
            raise PreconditionFailed('already exists')
        self.bucket.put(self.name, data, self.metadata)


_SPANS = [dict(file_id='part', wall_offset=0, artifact_offset=0, len=1)]


@pytest.mark.parametrize(
    'bad_manifest',
    [b'{', b'\xff', b'[]', b'{}', b'[{}]', b'[null]', b'[1]', b'[{"len":NaN}]']
    + [json.dumps([dict(_SPANS[0], len=value)]).encode() for value in (float('nan'), 10**400)],
)
@pytest.mark.parametrize('audio_present', [False, True])
def test_corrupt_manifest_pair_is_generation_matched_miss_then_rebuilt(bad_manifest, audio_present):
    bucket = _Bucket()
    blob = bucket.blob('playback/synthetic/conversation.mp3')
    if audio_present:
        bucket.put(blob.name, b'bad-audio', {'playback_manifest': 'v1'})
    manifest_name = blob.name + '.manifest.json'
    bucket.put(manifest_name, bad_manifest)
    observed = {name: obj[0] for name, obj in bucket.objects.items()}
    assert cache.cached_manifest(blob) is None
    assert dict(bucket.deletes) == observed
    assert not bucket.objects
    assert cache.write_once(blob, b'mp3', spans=_SPANS)
    assert cache.cached_manifest(blob) == (3, _SPANS)


@pytest.mark.parametrize('replacement', ['audio', 'manifest'])
def test_corruption_repair_never_deletes_concurrent_replacement(monkeypatch, replacement):
    bucket = _Bucket()
    blob = bucket.blob('playback/synthetic/conversation.mp3')
    bucket.put(blob.name, b'bad-audio')
    sidecar = bucket.blob(blob.name + '.manifest.json')
    bucket.put(sidecar.name, b'{')
    original = _Blob.delete
    repaired = []

    def replace_then_delete(target, *, if_generation_match):
        if not repaired:
            repaired.append(True)
            if replacement == 'audio':
                bucket.put(blob.name, b'replacement')
            bucket.put(sidecar.name, json.dumps(_SPANS).encode())
        return original(target, if_generation_match=if_generation_match)

    monkeypatch.setattr(_Blob, 'delete', replace_then_delete)
    assert cache.cached_manifest(blob) is None
    assert bucket.objects[sidecar.name][1] == json.dumps(_SPANS).encode()
    if replacement == 'audio':
        assert bucket.objects[blob.name][1] == b'replacement'
        assert not bucket.deletes
    else:
        assert [name for name, _ in bucket.deletes] == [blob.name]
    cache.write_once(blob, b'mp3', spans=_SPANS)
    assert cache.cached_manifest(blob)[1] == _SPANS


def test_legacy_blob_missing_sidecar_needs_only_one_reencode(monkeypatch):
    bucket = _Bucket()
    blob = bucket.blob('playback/synthetic/conversation.mp3')
    bucket.put(blob.name, b'mp3')  # no metadata marker, no sidecar
    encoder = Mock(return_value=(b'mp3', _SPANS))
    monkeypatch.setattr(build, 'build_conversation_playback_artifact', encoder)
    monkeypatch.setattr(build, 'get_conversation_playback_manifest', lambda *_: cache.cached_manifest(blob))
    monkeypatch.setattr(
        build, 'upload_conversation_playback_artifact', lambda *a, spans: cache.write_once(blob, a[2], spans=spans)
    )
    generation = bucket.objects[blob.name][0]
    for _ in range(2):  # a failed Firestore stamp retries through the same path
        assert build.ensure_conversation_artifact('synthetic', 'conversation', [], 0, 'version') == (3, _SPANS)
    encoder.assert_called_once()
    assert bucket.objects[blob.name][0] == generation
    assert not bucket.deletes


@pytest.mark.parametrize('version,demand', [(1, False), (2, False), (2, True)])
@pytest.mark.asyncio
async def test_http_superseded_tasks_do_no_artifact_work(monkeypatch, route_app, version, demand):
    import httpx

    app, sync = route_app
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('PLAYBACK_ON_DEMAND_ENABLED', 'true' if demand else 'false')
    row = dict(started_at=1000.0, audio_files=[dict(id='current', chunk_timestamps=[1000.0])])
    release, file_lookup, conversation_lookup, file_build, conversation_build, stamp = (Mock() for _ in range(6))
    monkeypatch.setattr(sync, 'try_acquire_job_run_lock', lambda *_: 'token')
    monkeypatch.setattr(sync, 'release_job_run_lock', release)
    monkeypatch.setattr(sync, 'should_skip_background_account_mutation', lambda *_: False)
    monkeypatch.setattr(sync.conversations_db, 'get_conversation', lambda *_: row)
    monkeypatch.setattr(sync.conversations_db, 'update_conversation', stamp)
    monkeypatch.setattr(sync, 'get_playback_artifact_signed_url', file_lookup)
    monkeypatch.setattr(sync, 'get_conversation_playback_signed_url', conversation_lookup)
    monkeypatch.setattr(sync.sync_playback, 'build_playback_artifact', file_build)
    monkeypatch.setattr(build, 'ensure_conversation_artifact', conversation_build)
    payload = dict(schema_version=version, uid='synthetic', conversation_id='conversation', on_demand=demand)
    payload.update(dict(audio_file_id='obsolete', timestamps=[999.0]) if version == 1 else dict(fingerprint='obsolete'))
    before = cache.PLAYBACK_WRITES.labels('skipped')._value.get()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        result = await client.post('/v2/audio-merge-jobs/run', json=payload)
    assert result.status_code == 200 and result.json() == {'status': 'superseded'}
    for work in (file_lookup, conversation_lookup, file_build, conversation_build, stamp):
        work.assert_not_called()
    release.assert_called_once()
    assert cache.PLAYBACK_WRITES.labels('skipped')._value.get() == before + 1


@pytest.mark.asyncio
async def test_http_corrupt_sidecar_recovers_on_last_attempt_without_unavailable_marker(monkeypatch, route_app):
    import httpx
    from utils.other import storage

    app, sync = route_app
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('PLAYBACK_ON_DEMAND_ENABLED', 'false')
    row = dict(started_at=1000.0, audio_files=[dict(id='part', chunk_timestamps=[1000.0])])
    bucket = _Bucket()
    blob = bucket.blob('playback/synthetic/conversation.mp3')
    bucket.put(blob.name, b'bad-audio', {'playback_manifest': 'v1'})
    bucket.put(blob.name + '.manifest.json', b'[]')
    monkeypatch.setattr(storage, '_conversation_playback_blob', lambda *_: blob)
    monkeypatch.setattr(sync, 'try_acquire_job_run_lock', lambda *_: 'token')
    monkeypatch.setattr(sync, 'release_job_run_lock', lambda *_: None)
    monkeypatch.setattr(sync, 'should_skip_background_account_mutation', lambda *_: False)
    monkeypatch.setattr(sync.conversations_db, 'get_conversation', lambda *_: row)
    monkeypatch.setattr(sync.conversations_db, 'update_conversation', lambda u, c, data: row.update(data) or True)
    marker = Mock()
    monkeypatch.setattr(sync, 'mark_conversation_playback_unavailable', marker)
    monkeypatch.setattr(sync, 'get_sync_tasks_max_attempts', lambda: 3)
    app.dependency_overrides[sync.verify_audio_merge_cloud_tasks_oidc] = lambda: 2
    encoder = Mock(return_value=(b'mp3', _SPANS))
    monkeypatch.setattr(build, 'build_conversation_playback_artifact', encoder)
    payload = dict(
        schema_version=2,
        uid='synthetic',
        conversation_id='conversation',
        fingerprint=storage.compute_audio_files_fingerprint(row['audio_files']),
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        result = await client.post(
            '/v2/audio-merge-jobs/run', json=payload, headers={'X-CloudTasks-TaskRetryCount': '2'}
        )
    assert result.status_code == 200 and result.json()['status'] == 'done'
    marker.assert_not_called()
    encoder.assert_called_once()
    assert cache.cached_manifest(blob) == (3, _SPANS)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'mode',
    [
        'success',
        'timeout',
        'off',
        'newer_marker',
        'refused',
        'saturated',
        'error',
        'marker_retired_before_read',
        'retire_error',
        'no_objects',
    ],
)
async def test_empty_sealed_projection_repairs_on_first_http_open(monkeypatch, route_app, caplog, mode):
    import httpx
    import threading
    import asyncio
    from database import record_projection_rebuild
    from utils.batch_pipeline import record_projection_rebuild as repair
    from utils.sync import playback_metadata
    from utils.executors import ExecutorSaturatedError

    app, sync = route_app
    monkeypatch.setattr(playback_metadata, '_coordinator', playback_metadata.DemandCoordinator())
    enabled = mode != 'off'
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    for key in (
        'PUSHER_RECORD_CLOSE_NOTIFY_ENABLED',
        'PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED',
        'PUSHER_RECORD_SEAL_WAKE_ENABLED',
    ):
        monkeypatch.setenv(key, 'true' if enabled else 'false')
    app.dependency_overrides[sync.auth.get_current_user_uid] = lambda: 'synthetic'
    row = {
        'audio_files': [],
        'record_lane_owner': 'batch_live_v1',
        'private_cloud_sync_enabled': True,
        'record_audio_closed': True,
    }
    monkeypatch.setattr(sync.conversations_db, 'get_conversation', lambda *a, **kw: dict(row))

    def readback(*args, **kwargs):
        if mode == 'marker_retired_before_read':
            return {**row, 'audio_files': [dict(id='part', duration=1, chunk_timestamps=[100])]}
        return dict(row)

    monkeypatch.setattr(sync.conversations_db, 'get_conversation_raw_snapshot', readback)
    read = Mock(return_value=None if mode == 'marker_retired_before_read' else 'old')
    monkeypatch.setattr(record_projection_rebuild, 'pending_version', read)
    monkeypatch.setattr(record_projection_rebuild, 'preflight_projection', lambda *args: True)
    release, finished = threading.Event(), threading.Event()
    marker = {'version': 'old'}

    def rebuild(*args):
        if mode == 'timeout':
            assert release.wait(5)
        if mode == 'refused':
            finished.set()
            return False
        if mode == 'no_objects':
            finished.set()
            return 'no_objects'
        if mode == 'error':
            finished.set()
            raise RuntimeError('PRIVATE-SDK-DETAIL-CANARY')
        row['audio_files'] = [dict(id='part', duration=1, chunk_timestamps=[100])]
        if mode == 'newer_marker':
            marker['version'] = 'new'
        return True

    def retire(*args, observed_update_time):
        assert observed_update_time == 'old'
        if mode == 'retire_error':
            finished.set()
            raise OSError('PRIVATE-SDK-DETAIL-CANARY')
        if marker.get('version') == observed_update_time:
            marker.clear()
        finished.set()
        return not marker

    discovery = Mock(side_effect=rebuild)
    deletion = Mock(side_effect=retire)
    monkeypatch.setattr(repair, 'rebuild', discovery)
    monkeypatch.setattr(record_projection_rebuild, 'retire_observed', deletion)
    monkeypatch.setattr(playback_metadata, 'OPEN_TIMEOUT_SECONDS', 0.01 if mode == 'timeout' else 2)
    if mode == 'saturated':
        monkeypatch.setattr(playback_metadata, 'submit_with_context', Mock(side_effect=ExecutorSaturatedError()))
    monkeypatch.setattr(sync.sync_playback, 'is_audio_merge_dispatch_enabled', lambda: True)
    monkeypatch.setattr(sync.sync_playback, 'get_playback_artifact_signed_url', lambda *a: 'signed')
    monkeypatch.setattr(sync.sync_playback, '_conversation_audio_urls_entry', lambda *a: {'status': 'unavailable'})
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            response = await client.get('/v1/sync/audio/conversation/urls')
            if mode == 'no_objects':
                repeat = await client.get('/v1/sync/audio/conversation/urls')
                assert repeat.status_code == 200 and repeat.json()['poll_after_ms'] == 5000
        if mode == 'error':
            assert response.status_code == 200 and response.json()['poll_after_ms'] == 5000 and marker
            assert 'PRIVATE-SDK-DETAIL-CANARY' not in response.text + caplog.text
            deletion.assert_not_called()
        elif mode == 'refused':
            assert response.status_code == 404 and marker
            deletion.assert_not_called()
        elif mode in {'timeout', 'off', 'saturated', 'no_objects'}:
            assert response.status_code == 200
            assert response.json() == {
                'audio_files': [],
                'conversation_audio': None,
                'original_file_ids': [],
                'poll_after_ms': 5000 if enabled else None,
            }
            deletion.assert_not_called()
        else:
            assert response.status_code == 200
            assert response.json()['audio_files'][0]['id'] == 'part'
            assert response.json()['audio_files'][0]['signed_url'] == 'signed'
            if mode == 'marker_retired_before_read':
                deletion.assert_not_called()
            else:
                assert marker == (
                    {'version': 'new'}
                    if mode == 'newer_marker'
                    else {'version': 'old'} if mode == 'retire_error' else {}
                )
                deletion.assert_called_once()
    finally:
        release.set()
        if enabled and mode not in {'saturated', 'marker_retired_before_read'}:
            assert await asyncio.to_thread(finished.wait, 5)
    assert read.call_count == int(enabled and mode != 'saturated')
    assert discovery.call_count == int(enabled and mode not in {'saturated', 'marker_retired_before_read'})
