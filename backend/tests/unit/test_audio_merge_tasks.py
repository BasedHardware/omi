"""
Tests for the audio-merge Cloud Tasks pipeline (conversation playback).

Playback used to merge audio chunks inline in request paths (/urls merged the
first uncached file synchronously and unbounded; the app's pending fallback
hit /download which also merged in-request) — long conversations always timed
out. Merges now run as Cloud Tasks jobs building a 30-day MP3 artifact under
playback/; request paths are pure metadata reads.
"""

import asyncio
import os
import sys
import unittest
from datetime import datetime
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from config import audio_archive

# routers.sync (imported at module scope below) constructs Typesense / OpenAI
# clients at import; provide hermetic dummy config so the import succeeds without
# network. Matches the OPENAI_API_KEY default that conftest already sets.
os.environ.setdefault('TYPESENSE_API_KEY', 'test-typesense-key')
os.environ.setdefault('TYPESENSE_HOST', 'localhost')
os.environ.setdefault('TYPESENSE_HOST_PORT', '8108')
os.environ.setdefault('TYPESENSE_PROTOCOL', 'http')

# Imported at module scope (not inside the test) so the heavy routers.sync import cost
# lands in collection, keeping the per-test call within the fast-unit duration guard.
import routers.sync as routers_sync  # noqa: E402

BACKEND_DIR = os.path.join(os.path.dirname(__file__), '..', '..')


def _read_source(rel_path):
    with open(os.path.join(BACKEND_DIR, rel_path), encoding='utf-8') as f:
        return f.read()


def _load_cloud_tasks():
    import importlib.util

    mock = MagicMock()
    saved = sys.modules.get('google.cloud.tasks_v2')
    sys.modules['google.cloud.tasks_v2'] = mock
    # If another test already imported the real package, `from google.cloud
    # import tasks_v2` resolves via the parent-package ATTRIBUTE and bypasses
    # sys.modules — patch the attribute too so load order can't leak the real
    # client into this module.
    google_cloud_pkg = sys.modules.get('google.cloud')
    sentinel = object()
    saved_attr = getattr(google_cloud_pkg, 'tasks_v2', sentinel) if google_cloud_pkg else sentinel
    if google_cloud_pkg is not None:
        google_cloud_pkg.tasks_v2 = mock
    try:
        spec = importlib.util.spec_from_file_location(
            'cloud_tasks_audio_test', os.path.join(BACKEND_DIR, 'utils', 'cloud_tasks.py')
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        if saved is None:
            sys.modules.pop('google.cloud.tasks_v2', None)
        else:
            sys.modules['google.cloud.tasks_v2'] = saved
        if google_cloud_pkg is not None:
            if saved_attr is sentinel:
                try:
                    delattr(google_cloud_pkg, 'tasks_v2')
                except AttributeError:
                    pass
            else:
                google_cloud_pkg.tasks_v2 = saved_attr


AUDIO_ENV = {
    'SYNC_TASKS_PROJECT': 'proj',
    'SYNC_TASKS_LOCATION': 'us-central1',
    'AUDIO_MERGE_TASKS_QUEUE': 'audio-merge',
    'AUDIO_MERGE_HANDLER_URL': 'https://backend-sync.example.com/v2/audio-merge-jobs/run',
    'SYNC_TASKS_INVOKER_SA': 'invoker@proj.iam.gserviceaccount.com',
}

# Production clone of backend-sync onto backend-sync-backfill overlays these to the
# backfill worker's own sync-jobs URL while leaving AUDIO_MERGE_HANDLER_URL pointing
# at backend-sync. That pair is the live 403: token audience != handler URL.
BACKFILL_CLONE_ENV = {
    **AUDIO_ENV,
    'SYNC_TASKS_HANDLER_URL': 'https://backend-sync-backfill.example.com/v2/sync-jobs/run',
    'SYNC_TASKS_OIDC_AUDIENCE': 'https://backend-sync-backfill.example.com/v2/sync-jobs/run',
}


def _request_with(headers: dict):
    request = MagicMock()
    request.headers = headers
    return request


class TestEnqueueAudioMergeJob:
    def test_task_named_by_conversation_and_file(self):
        ct = _load_cloud_tasks()
        with patch.dict(os.environ, AUDIO_ENV):
            client = MagicMock()
            with patch.object(ct, '_get_tasks_client', return_value=client):
                ct.enqueue_audio_merge_job(
                    {'conversation_id': 'conv1', 'audio_file_id': 'file1', 'uid': 'u', 'timestamps': [1.0]}
                )
            client.task_path.assert_called_once_with('proj', 'us-central1', 'audio-merge', 'am-conv1-file1')
            client.create_task.assert_called_once()

    def test_schema_v2_task_named_by_conversation_and_fingerprint(self):
        # Conversation-level artifact builds embed the audio_files fingerprint in
        # the task name so rebuilds after late chunks get a fresh name instead of
        # hitting the named-task tombstone.
        ct = _load_cloud_tasks()
        with patch.dict(os.environ, AUDIO_ENV):
            client = MagicMock()
            with patch.object(ct, '_get_tasks_client', return_value=client):
                ct.enqueue_audio_merge_job(
                    {'schema_version': 2, 'conversation_id': 'conv1', 'fingerprint': 'abc123def456', 'uid': 'u'}
                )
            client.task_path.assert_called_once_with('proj', 'us-central1', 'audio-merge', 'amc-conv1-abc123def456')
            client.create_task.assert_called_once()

    def test_incomplete_env_raises(self):
        ct = _load_cloud_tasks()
        env = dict(AUDIO_ENV)
        env.pop('AUDIO_MERGE_TASKS_QUEUE')
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop('AUDIO_MERGE_TASKS_QUEUE', None)
            with pytest.raises(RuntimeError):
                ct.enqueue_audio_merge_job({'conversation_id': 'c', 'audio_file_id': 'f'})

    def test_dispatch_flag_default_inline(self):
        ct = _load_cloud_tasks()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('AUDIO_MERGE_DISPATCH_MODE', None)
            assert ct.is_audio_merge_dispatch_enabled() is False
        with patch.dict(os.environ, {'AUDIO_MERGE_DISPATCH_MODE': 'cloud_tasks'}):
            assert ct.is_audio_merge_dispatch_enabled() is True

    def test_enqueued_audience_matches_handler_when_sync_audience_is_backfill(self):
        """Regression: backfill clones overlay SYNC_TASKS_* to the backfill worker
        while AUDIO_MERGE_HANDLER_URL still names backend-sync. The minted OIDC
        audience must be the merge handler URL, not the sync-jobs audience.
        """
        ct = _load_cloud_tasks()
        merge_url = BACKFILL_CLONE_ENV['AUDIO_MERGE_HANDLER_URL']
        with patch.dict(os.environ, BACKFILL_CLONE_ENV), patch.object(ct, 'enqueue_named_task') as enqueue:
            ct.enqueue_audio_merge_job(
                {'conversation_id': 'conv1', 'audio_file_id': 'file1', 'uid': 'u', 'timestamps': [1.0]}
            )
        enqueue.assert_called_once()
        assert enqueue.call_args.args[1] == merge_url
        assert enqueue.call_args.kwargs['audience'] == merge_url
        assert enqueue.call_args.kwargs['audience'] != BACKFILL_CLONE_ENV['SYNC_TASKS_OIDC_AUDIENCE']

    def test_schema_v2_enqueued_audience_matches_handler_when_sync_audience_is_backfill(self):
        ct = _load_cloud_tasks()
        merge_url = BACKFILL_CLONE_ENV['AUDIO_MERGE_HANDLER_URL']
        with patch.dict(os.environ, BACKFILL_CLONE_ENV), patch.object(ct, 'enqueue_named_task') as enqueue:
            ct.enqueue_audio_merge_job(
                {'schema_version': 2, 'conversation_id': 'conv1', 'fingerprint': 'abc123def456', 'uid': 'u'}
            )
        assert enqueue.call_args.kwargs['audience'] == merge_url
        assert enqueue.call_args.args[1] == merge_url

    def test_audio_merge_oidc_verification_uses_handler_url_not_sync_audience(self):
        ct = _load_cloud_tasks()
        merge_url = BACKFILL_CLONE_ENV['AUDIO_MERGE_HANDLER_URL']
        claims = {'email': BACKFILL_CLONE_ENV['SYNC_TASKS_INVOKER_SA'], 'email_verified': True}
        with patch.dict(os.environ, BACKFILL_CLONE_ENV), patch.object(
            ct.id_token, 'verify_oauth2_token', return_value=claims
        ) as verify:
            assert ct.verify_audio_merge_cloud_tasks_oidc(_request_with({'authorization': 'Bearer t'})) == 0
        assert verify.call_args.kwargs['audience'] == merge_url
        assert verify.call_args.kwargs['audience'] != BACKFILL_CLONE_ENV['SYNC_TASKS_OIDC_AUDIENCE']

    @pytest.mark.parametrize('tag', ['probe-w1', 'probe-w2'])
    def test_staging_tag_tasks_use_base_service_audience(self, tag):
        ct = _load_cloud_tasks()
        host = 'backend-sync-staging-abc-uc.a.run.app'
        handler = f'https://{tag}---{host}/v2/audio-merge-jobs/run'
        base = f'https://{host}'
        env = {
            **AUDIO_ENV,
            'K_SERVICE': 'backend-sync-staging',
            'OMI_DEPLOYMENT': 'staging',
            'AUDIO_MERGE_HANDLER_URL': handler,
            'SYNC_TASKS_OIDC_AUDIENCE': base,
        }
        payload = {'conversation_id': 'conv1', 'audio_file_id': 'file1', 'uid': 'owner'}
        with patch.dict(os.environ, env), patch.object(ct, 'enqueue_named_task') as enqueue, patch.object(
            ct, 'verify_configured_cloud_tasks_oidc'
        ) as verify:
            ct.enqueue_audio_merge_job(payload)
            ct.enqueue_audio_merge_job_deferred(payload, 10)
            ct.verify_audio_merge_cloud_tasks_oidc(_request_with({'authorization': 'Bearer t'}))
            for call in enqueue.call_args_list:
                assert call.args[1] == handler
                assert call.kwargs['audience'] == base
            assert verify.call_args.kwargs['audience'] == base

        with patch.dict(os.environ, {**env, 'K_SERVICE': 'backend-sync'}):
            assert ct._audio_merge_oidc_audience() == handler

    def test_retired_separate_merge_worker_env_is_inert(self):
        """The separate merge worker phase was retired on 2026-11-22 (SCA-3691).

        A leftover or reintroduced worker URL and enable flag must change
        neither the dispatch target, the minted audience, nor the accepted
        audience: widening any of them would send paid merge work to an
        unprovisioned service.
        """
        ct = _load_cloud_tasks()
        merge_url = AUDIO_ENV['AUDIO_MERGE_HANDLER_URL']
        retired_env = {
            **AUDIO_ENV,
            'AUDIO_MERGE_WORKER_URL': 'https://retired-merge-worker.example.com/v2/audio-merge-jobs/run',
            'AUDIO_ARCHIVE_SEPARATE_MERGE_ENABLED': 'true',
            'AUDIO_ARCHIVE_PERCENT': '100',
        }
        claims = {'email': AUDIO_ENV['SYNC_TASKS_INVOKER_SA'], 'email_verified': True}
        with patch.dict(os.environ, retired_env), patch.object(ct, 'enqueue_named_task') as enqueue, patch.object(
            ct.id_token, 'verify_oauth2_token', return_value=claims
        ) as verify:
            assert audio_archive.admitted('owner', 'SEPARATE_MERGE') is False
            assert ct._audio_merge_handler_url() == merge_url
            ct.enqueue_audio_merge_job({'conversation_id': 'conv1', 'audio_file_id': 'file1', 'uid': 'owner'})
            assert enqueue.call_args.args[1] == merge_url
            assert enqueue.call_args.kwargs['audience'] == merge_url
            assert ct.verify_audio_merge_cloud_tasks_oidc(_request_with({'authorization': 'Bearer t'})) == 0
            assert verify.call_args.kwargs['audience'] == merge_url
            assert not isinstance(verify.call_args.kwargs['audience'], list)

    def test_token_minted_for_retired_worker_audience_is_refused(self):
        """A task token whose audience is the retired worker URL gets a 403.

        Stands in for google.oauth2.id_token.verify_oauth2_token's audience
        check with its permissive shape: the token audience may match the
        expected audience or any member of a list. Only the signature check
        is faked; the accepted-audience decision is the production code's.
        """
        ct = _load_cloud_tasks()
        handler_url = AUDIO_ENV['AUDIO_MERGE_HANDLER_URL']
        worker_url = 'https://retired-merge-worker.example.com/v2/audio-merge-jobs/run'
        token_audience = {'handler-token': handler_url, 'worker-token': worker_url}

        def verify_stub(token, request, audience):
            allowed = audience if isinstance(audience, list) else [audience]
            if token_audience[token] not in allowed:
                raise ValueError("Audience doesn't match")
            return {'email': AUDIO_ENV['SYNC_TASKS_INVOKER_SA'], 'email_verified': True}

        with patch.dict(os.environ, {**AUDIO_ENV, 'AUDIO_MERGE_WORKER_URL': worker_url}), patch.object(
            ct.id_token, 'verify_oauth2_token', side_effect=verify_stub
        ):
            accepted = ct.verify_audio_merge_cloud_tasks_oidc(_request_with({'authorization': 'Bearer handler-token'}))
            with pytest.raises(HTTPException) as refused:
                ct.verify_audio_merge_cloud_tasks_oidc(_request_with({'authorization': 'Bearer worker-token'}))
        assert accepted == 0
        assert refused.value.status_code == 403


class TestPlaybackReadPathsStructure:
    """Request paths must never merge when artifact dispatch is enabled."""

    def test_handler_endpoint_exists_with_oidc(self):
        src = _read_source(os.path.join('routers', 'sync.py'))
        assert '"/v2/audio-merge-jobs/run"' in src
        handler = src[src.index('async def run_audio_merge_job') :]
        assert 'Depends(verify_audio_merge_cloud_tasks_oidc)' in handler[:200]
        assert 'Depends(verify_cloud_tasks_oidc)' not in handler[:200]
        assert 'try_acquire_job_run_lock' in handler
        assert 'status_code=409' in handler
        assert "reason': 'chunks_missing'" in handler
        assert 'audio_merge_failed_final' in handler

    def test_artifact_urls_path_never_merges(self):
        src = _read_source(os.path.join('utils', 'sync', 'playback.py'))
        fn = src[src.index('def _get_audio_urls_via_artifacts') : src.index('def _get_audio_urls_inline')]
        assert 'precache_audio_file' not in fn
        assert 'get_or_create_merged_audio' not in fn
        assert 'download_audio_chunks_and_merge' not in fn
        assert 'enqueue_conversation_audio_merge' in fn
        assert 'poll_after_ms' in fn

    def test_urls_endpoint_gated(self):
        src = _read_source(os.path.join('utils', 'sync', 'playback.py'))
        fn = src[src.index('def get_audio_signed_urls') : src.index('def _get_artifact_download_payload')]
        assert 'is_audio_merge_dispatch_enabled()' in fn

    def test_download_endpoint_returns_202_on_miss(self):
        src = _read_source(os.path.join('utils', 'sync', 'playback.py'))
        start = src.index('def _get_artifact_download_payload')
        section = src[start : src.index('def _get_inline_download_payload')]
        assert 'download_playback_artifact' in section
        response_fn = src[src.index('def download_audio_file_response') : src.index('def build_playback_artifact')]
        assert 'status_code=202' in response_fn

    def test_mp3_export_settings(self):
        src = _read_source(os.path.join('utils', 'sync', 'playback.py'))
        fn = src[src.index('def build_playback_artifact') :]
        assert "format='mp3'" in fn
        assert "bitrate='48k'" in fn
        assert 'fill_gaps=True' in fn

    def test_handler_timeout_override_wired(self):
        src = _read_source('main.py')
        assert '"/v2/audio-merge-jobs/run"' in src
        assert 'HTTP_AUDIO_MERGE_RUN_TIMEOUT' in src


class TestUnavailableContract:
    """Unbuildable audio (chunks gone) must surface as terminal 'unavailable',
    never as pending-forever (named-task tombstones block re-enqueues)."""

    def test_handler_marks_unavailable_on_chunks_missing(self):
        src = _read_source(os.path.join('routers', 'sync.py'))
        handler = src[src.index('async def run_audio_merge_job') :]
        missing = handler[handler.index('except FileNotFoundError') : handler.index("'chunks_missing'}")]
        assert 'mark_playback_unavailable' in missing

    def test_urls_reports_unavailable_without_enqueue(self, monkeypatch):
        playback = routers_sync.sync_playback
        monkeypatch.setattr(playback, 'get_playback_artifact_signed_url', lambda *_: None)
        monkeypatch.setattr(playback, 'get_merged_audio_signed_url', lambda *_: None)
        monkeypatch.setattr(playback, 'is_playback_unavailable', lambda *_: True)
        monkeypatch.setattr(playback, 'get_playback_failure_retry_epoch', lambda *_: None)
        monkeypatch.setattr(playback, '_conversation_audio_urls_entry', lambda *_: {'status': 'unavailable'})
        enqueue = MagicMock()
        monkeypatch.setattr(playback, 'enqueue_conversation_audio_merge', enqueue)
        result = playback._get_audio_urls_via_artifacts('u', 'c', [{'id': 'file'}])
        assert result['audio_files'][0]['status'] == 'unavailable'
        enqueue.assert_not_called()

    def test_storage_marker_helpers(self):
        src = _read_source(os.path.join('utils', 'other', 'storage.py'))
        assert 'def mark_playback_unavailable' in src
        assert 'def is_playback_unavailable' in src
        assert '.unavailable' in src

    def test_app_treats_unavailable_as_terminal(self):
        src = _read_source(os.path.join('..', 'app', 'lib', 'backend', 'http', 'api', 'audio.dart'))
        assert "f.status != 'unavailable'" in src


class TestStorageArtifactHelpers:
    def test_playback_prefix_and_helpers(self):
        src = _read_source(os.path.join('utils', 'other', 'storage.py'))
        assert "PLAYBACK_ARTIFACT_PREFIX = 'playback'" in src
        assert 'def get_playback_artifact_signed_url' in src
        assert 'def download_playback_artifact' in src
        assert 'def upload_playback_artifact' in src
        assert "content_type='audio/mpeg'" in _read_source(os.path.join('utils', 'other', 'playback_cache.py'))

    def test_precache_gates_to_enqueue(self):
        src = _read_source(os.path.join('utils', 'other', 'storage.py'))
        fn = src[src.index('def precache_conversation_audio') :]
        assert 'is_audio_merge_dispatch_enabled()' in fn[:1200]
        assert 'enqueue_conversation_audio_merge' in fn[:1200]


class TestV2HandlerRetrySemantics:
    """The v2 conversation-merge dispatch must NOT be masked by the invalid-payload
    catch-all. A transient GCS/Firestore failure has to propagate (500 -> Cloud Tasks
    retry); acking it 200 permanently loses the playback artifact because the named
    task's tombstone blocks re-enqueue.
    """

    class _FakeRequest:
        def __init__(self, payload=None, raise_on_json=None):
            self._payload = payload
            self._raise_on_json = raise_on_json

        async def json(self):
            if self._raise_on_json is not None:
                raise self._raise_on_json
            return self._payload

    async def test_v2_transient_error_propagates_for_retry(self):
        from unittest.mock import AsyncMock, patch

        payload = {'schema_version': 2, 'conversation_id': 'c1', 'uid': 'u1', 'fingerprint': 'fp'}
        with patch.object(
            routers_sync, '_run_conversation_merge_job', new=AsyncMock(side_effect=RuntimeError('gcs 503'))
        ):
            with pytest.raises(RuntimeError):
                await routers_sync.run_audio_merge_job(self._FakeRequest(payload), task_retry_count=0)

    async def test_malformed_payload_still_dropped_200(self):
        req = self._FakeRequest(raise_on_json=ValueError('bad json'))
        resp = await routers_sync.run_audio_merge_job(req, task_retry_count=0)
        assert resp.status_code == 200
        assert b'invalid_payload' in resp.body


class TestConversationMergeStartedAtCoercion:
    """Firestore rows written before the datetime-only invariant can carry
    ``started_at`` as an ISO string, a bare epoch number, or leave it/``created_at``
    both unset. ``.timestamp()`` on any of those crashes with an unhandled
    AttributeError that isn't caught anywhere in this job, so the task retries
    forever on a 500 instead of ever reaching the max-attempts final-failure path.
    """

    @staticmethod
    def _patched(conversation, build_side_effect):
        return (
            patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='tok'),
            patch.object(routers_sync, 'release_job_run_lock'),
            patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False),
            patch.object(routers_sync.conversations_db, 'get_conversation', return_value=conversation),
            patch.object(routers_sync, 'compute_audio_files_fingerprint', return_value='fp1'),
            patch.object(routers_sync.sync_playback, 'conversation_merge_fingerprint', return_value='fp1'),
            patch.object(
                routers_sync.playback_build, 'build_conversation_playback_artifact', side_effect=build_side_effect
            ),
            patch.object(routers_sync.playback_build, 'upload_conversation_playback_artifact'),
            patch.object(routers_sync.playback_build, 'get_conversation_playback_manifest', return_value=None),
            patch.object(routers_sync.conversations_db, 'update_conversation'),
        )

    async def test_iso_string_started_at_does_not_crash(self):
        conversation = {
            'started_at': '2026-01-01T00:00:00+00:00',
            'audio_files': [{'id': 'af1', 'chunk_timestamps': [100.0, 101.0]}],
        }
        payload = {'uid': 'u1', 'conversation_id': 'c1', 'fingerprint': 'fp1'}
        captured = {}

        def fake_build(uid, conversation_id, audio_files, started_at_ts, *, strict_sources=False):
            captured['started_at_ts'] = started_at_ts
            return b'mp3', [{'len': 1.0, 'wall_offset': 0.0}]

        patches = self._patched(conversation, fake_build)
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            result = await routers_sync._run_conversation_merge_job(payload, task_retry_count=0)

        assert result.status_code == 200
        assert captured['started_at_ts'] == datetime.fromisoformat('2026-01-01T00:00:00+00:00').timestamp()

    async def test_missing_started_at_falls_back_to_earliest_chunk_timestamp(self):
        conversation = {
            'started_at': None,
            'audio_files': [{'id': 'af1', 'chunk_timestamps': [150.0, 200.0]}],
        }
        payload = {'uid': 'u1', 'conversation_id': 'c1', 'fingerprint': 'fp1'}
        captured = {}

        def fake_build(uid, conversation_id, audio_files, started_at_ts, *, strict_sources=False):
            captured['started_at_ts'] = started_at_ts
            return b'mp3', [{'len': 1.0, 'wall_offset': 0.0}]

        patches = self._patched(conversation, fake_build)
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            result = await routers_sync._run_conversation_merge_job(payload, task_retry_count=0)

        assert result.status_code == 200
        assert captured['started_at_ts'] == 150.0


class TestConversationMergeStampFailure:
    """The Firestore stamp runs after the MP3 upload. A stamp failure on the final
    Cloud Tasks attempt must write the merge_failed marker (so /urls can retry after
    the cooldown) instead of 500-ing behind the hourly task name's tombstone."""

    @staticmethod
    async def _run(task_retry_count):
        conversation = {
            'started_at': '2026-01-01T00:00:00+00:00',
            'audio_files': [{'id': 'af1', 'chunk_timestamps': [100.0, 101.0]}],
        }
        payload = {'uid': 'u1', 'conversation_id': 'c1', 'fingerprint': 'fp1'}

        def fake_build(uid, conversation_id, audio_files, started_at_ts, *, strict_sources=False):
            return b'mp3', [{'len': 1.0, 'wall_offset': 0.0}]

        patches = TestConversationMergeStartedAtCoercion._patched(conversation, fake_build)[:-1] + (
            patch.object(
                routers_sync.conversations_db, 'update_conversation', side_effect=RuntimeError('firestore 503')
            ),
            patch.object(routers_sync, 'get_sync_tasks_max_attempts', return_value=3),
        )
        marker = MagicMock()
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            stack.enter_context(patch.object(routers_sync, 'mark_conversation_playback_unavailable', marker))
            result = await routers_sync._run_conversation_merge_job(payload, task_retry_count=task_retry_count)
        return result, marker

    async def test_final_attempt_stamp_failure_marks_merge_failed(self):
        result, marker = await self._run(task_retry_count=2)
        assert result.status_code == 200
        assert b'failed_final' in result.body
        marker.assert_called_once_with('u1', 'c1', 'fp1', 'merge_failed')

    async def test_early_attempt_stamp_failure_retries_without_marker(self):
        result, marker = await self._run(task_retry_count=0)
        assert result.status_code == 500
        marker.assert_not_called()


class TestAudioMergeExecutorChoice:
    """Audio merge builds must run on postprocess_executor, never sync_executor."""

    @pytest.mark.parametrize('cancel', [False, True])
    async def test_schema_v1_build_playback_artifact_uses_postprocess_executor(self, cancel):
        seen_executors = []
        real_run_blocking = routers_sync.run_blocking
        build_started = asyncio.Event()
        finish_build = asyncio.Event()

        async def recording_run_blocking(executor, fn, *args, **kwargs):
            seen_executors.append((fn, executor))
            if fn is routers_sync.sync_playback.build_playback_artifact:
                if cancel:
                    build_started.set()
                    await finish_build.wait()
                return b'mp3-bytes'
            return await real_run_blocking(executor, fn, *args, **kwargs)

        payload = {'uid': 'u1', 'conversation_id': 'c1', 'audio_file_id': 'af1', 'timestamps': [100.0]}
        conversation = {'audio_files': [{'id': 'af1', 'chunk_timestamps': [100.0]}]}

        class _FakeReq:
            async def json(self):
                return payload

        with ExitStack() as stack:
            stack.enter_context(patch.object(routers_sync, 'run_blocking', side_effect=recording_run_blocking))
            stack.enter_context(
                patch.object(routers_sync, 'submit_with_context', side_effect=lambda _ex, fn, *a, **k: fn(*a, **k))
            )
            stack.enter_context(patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='tok'))
            stack.enter_context(patch.object(routers_sync, 'release_job_run_lock'))
            stack.enter_context(
                patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False)
            )
            stack.enter_context(
                patch.object(routers_sync.conversations_db, 'get_conversation', return_value=conversation)
            )
            stack.enter_context(patch.object(routers_sync, 'get_playback_artifact_signed_url', return_value=None))
            stack.enter_context(patch.object(routers_sync, 'upload_playback_artifact'))
            if cancel:
                task = asyncio.create_task(routers_sync.run_audio_merge_job(_FakeReq(), task_retry_count=0))
                await build_started.wait()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                # Lock stays held while the background build is still running...
                routers_sync.release_job_run_lock.assert_not_called()
                # ...and releases as soon as the build finishes.
                finish_build.set()
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                routers_sync.release_job_run_lock.assert_called_once_with('audio:c1:af1', 'tok')
            else:
                result = await routers_sync.run_audio_merge_job(_FakeReq(), task_retry_count=0)
                assert result.status_code == 200
                routers_sync.release_job_run_lock.assert_called_once()

        build_calls = [ex for fn, ex in seen_executors if fn is routers_sync.sync_playback.build_playback_artifact]
        assert build_calls == [routers_sync.postprocess_executor]

    @pytest.mark.parametrize('cancel', [False, True])
    async def test_schema_v2_ensure_conversation_artifact_uses_postprocess_executor(self, cancel):
        seen_executors = []
        real_run_blocking = routers_sync.run_blocking
        build_started = asyncio.Event()
        finish_build = asyncio.Event()

        async def recording_run_blocking(executor, fn, *args, **kwargs):
            seen_executors.append((fn, executor))
            if fn is routers_sync.playback_build.ensure_conversation_artifact:
                if cancel:
                    build_started.set()
                    await finish_build.wait()
                return 123, [{'len': 1.0, 'wall_offset': 0.0}]
            return await real_run_blocking(executor, fn, *args, **kwargs)

        conversation = {
            'started_at': '2026-01-01T00:00:00+00:00',
            'audio_files': [{'id': 'af1', 'chunk_timestamps': [100.0, 101.0]}],
        }
        payload = {'uid': 'u1', 'conversation_id': 'c1', 'fingerprint': 'fp1'}
        patches = TestConversationMergeStartedAtCoercion._patched(conversation, lambda *a, **k: (b'mp3', []))
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            stack.enter_context(patch.object(routers_sync, 'run_blocking', side_effect=recording_run_blocking))
            stack.enter_context(
                patch.object(routers_sync, 'submit_with_context', side_effect=lambda _ex, fn, *a, **k: fn(*a, **k))
            )
            if cancel:
                task = asyncio.create_task(routers_sync._run_conversation_merge_job(payload, task_retry_count=0))
                await build_started.wait()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                routers_sync.release_job_run_lock.assert_not_called()
                finish_build.set()
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                routers_sync.release_job_run_lock.assert_called_once_with('audio:c1:conversation', 'tok')
            else:
                result = await routers_sync._run_conversation_merge_job(payload, task_retry_count=0)
                assert result.status_code == 200
                routers_sync.release_job_run_lock.assert_called_once()

        build_calls = [
            ex for fn, ex in seen_executors if fn is routers_sync.playback_build.ensure_conversation_artifact
        ]
        assert build_calls == [routers_sync.postprocess_executor]


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-v']))
