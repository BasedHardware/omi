"""Tests for sync router audio merge Cloud Tasks job soft-deleted conversation access guard.

Verifies that soft-deleted conversations (deleted=True / tombstone)
are properly guarded and dropped without executing heavy audio merge processing
or mutating Firestore documents in:
- POST /v2/audio-merge-jobs/run (schema_version 2: conversation-level dense MP3 merge)
- POST /v2/audio-merge-jobs/run (schema_version 1: legacy single-file merge)
"""

from __future__ import annotations

import logging
import os
from unittest.mock import MagicMock, patch
import pytest

os.environ.setdefault('TYPESENSE_API_KEY', 'test-typesense-key')
os.environ.setdefault('TYPESENSE_HOST', 'localhost')
os.environ.setdefault('TYPESENSE_HOST_PORT', '8108')
os.environ.setdefault('TYPESENSE_PROTOCOL', 'http')
os.environ.setdefault('OPENAI_API_KEY', 'test-openai-key-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import routers.sync as routers_sync


@pytest.fixture(autouse=True)
def empty_playback_cache(monkeypatch):
    monkeypatch.setattr(routers_sync.playback_build, 'get_conversation_playback_manifest', lambda *_: None)


def _install_real_gcs_write_fence(monkeypatch):
    """Run mark_* / upload_* through the real owner gate and raise the fence.

    A stand-in for the marker function hides the second DestructiveOperationInProgress
    the final-attempt handler must catch. Forcing a real GCS bucket skips the
    local/offline short-circuit inside owner_storage_write_gate.
    """
    from database.legal_holds import DestructiveOperationInProgress
    from utils.other import storage as storage_mod

    fence_uids = []
    uploads = []

    class _Blob:
        def __init__(self, bucket, name):
            self.bucket = bucket
            self.name = name

        def exists(self):
            return False

        def upload_from_string(self, data, content_type=None):
            uploads.append(self.name)

    class _Bucket:
        def blob(self, name):
            return _Blob(self, name)

    class _Client:
        def bucket(self, name):
            return _Bucket()

    def blocked_fence(uid, *, firestore_client=None):
        fence_uids.append(uid)
        raise DestructiveOperationInProgress('external data write blocked by destructive operation')

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('PROVIDER_MODE', 'gcp')
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client())
    monkeypatch.setattr(storage_mod, 'uses_real_gcs_bucket', lambda bucket: True)
    monkeypatch.setattr(storage_mod, 'external_write_fence', blocked_fence)
    return fence_uids, uploads


def _assert_marker_fence_classified(caplog, fence_uids, uploads):
    assert fence_uids == ['user-1', 'user-1']
    assert uploads == []
    assert any(
        record.levelno == logging.INFO and 'unavailable marker deferred reason=destructive_operation' in record.message
        for record in caplog.records
    )
    assert all(
        record.exc_info in (None, (None, None, None)) for record in caplog.records if record.name == 'routers.sync'
    )


def _make_conversation(
    deleted: bool = False,
    conversation_id: str = 'conv-1',
    audio_files: list | None = None,
) -> dict:
    if audio_files is None:
        audio_files = [{'id': 'af1', 'chunk_timestamps': [100.0, 101.0]}]
    return {
        'id': conversation_id,
        'uid': 'user-1',
        'deleted': deleted,
        'audio_files': audio_files,
        'started_at': '2026-01-01T00:00:00+00:00',
    }


class TestV2ConversationAudioMergeTombstoneGuard:
    """Tests for _run_conversation_merge_job (schema_version 2) tombstone handling."""

    @pytest.mark.anyio
    async def test_v2_merge_drops_soft_deleted_conversation(self):
        """Job must immediately drop and ack task when conversation is soft-deleted."""
        deleted_conv = _make_conversation(deleted=True, conversation_id='conv-del-1')
        payload = {
            'schema_version': 2,
            'uid': 'user-1',
            'conversation_id': 'conv-del-1',
            'fingerprint': 'fp1',
        }
        mock_build = MagicMock()
        mock_upload = MagicMock()
        mock_update = MagicMock()

        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db, 'get_conversation', return_value=deleted_conv
        ), patch.object(
            routers_sync.playback_build, 'build_conversation_playback_artifact', mock_build
        ), patch.object(
            routers_sync.playback_build, 'upload_conversation_playback_artifact', mock_upload
        ), patch.object(
            routers_sync.conversations_db, 'update_conversation', mock_update
        ):

            resp = await routers_sync._run_conversation_merge_job(payload, task_retry_count=0)

        assert resp.status_code == 200
        assert b'"status":"dropped"' in resp.body
        assert b'"reason":"deleted_conversation"' in resp.body
        mock_build.assert_not_called()
        mock_upload.assert_not_called()
        mock_update.assert_not_called()

    @pytest.mark.anyio
    async def test_v2_merge_drops_nonexistent_conversation(self):
        """Job must drop and ack task when conversation does not exist."""
        payload = {
            'schema_version': 2,
            'uid': 'user-1',
            'conversation_id': 'conv-nonexistent',
            'fingerprint': 'fp1',
        }
        mock_build = MagicMock()

        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db, 'get_conversation', return_value=None
        ), patch.object(
            routers_sync.playback_build, 'build_conversation_playback_artifact', mock_build
        ):

            resp = await routers_sync._run_conversation_merge_job(payload, task_retry_count=0)

        assert resp.status_code == 200
        assert b'"status":"dropped"' in resp.body
        assert b'"reason":"deleted_conversation"' in resp.body
        mock_build.assert_not_called()

    @pytest.mark.anyio
    async def test_v2_merge_drops_conversation_without_audio_files(self):
        """Job must drop when conversation has no audio files."""
        conv_no_audio = _make_conversation(deleted=False, conversation_id='conv-no-audio', audio_files=[])
        payload = {
            'schema_version': 2,
            'uid': 'user-1',
            'conversation_id': 'conv-no-audio',
            'fingerprint': 'fp1',
        }
        mock_build = MagicMock()

        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db, 'get_conversation', return_value=conv_no_audio
        ), patch.object(
            routers_sync.playback_build, 'build_conversation_playback_artifact', mock_build
        ):

            resp = await routers_sync._run_conversation_merge_job(payload, task_retry_count=0)

        assert resp.status_code == 200
        assert b'"status":"dropped"' in resp.body
        assert b'"reason":"no_audio_files"' in resp.body
        mock_build.assert_not_called()

    @pytest.mark.anyio
    async def test_v2_merge_proceeds_for_active_conversation(self):
        """Job must proceed and build artifact when conversation is active."""
        active_conv = _make_conversation(deleted=False, conversation_id='conv-active')
        payload = {
            'schema_version': 2,
            'uid': 'user-1',
            'conversation_id': 'conv-active',
            'fingerprint': 'fp-active',
        }
        mock_build = MagicMock(return_value=(b'fake_mp3', [{'len': 1.0, 'wall_offset': 0.0}]))
        mock_upload = MagicMock()
        mock_update = MagicMock()

        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db, 'get_conversation', return_value=active_conv
        ), patch.object(
            routers_sync.sync_playback, 'conversation_merge_fingerprint', return_value='fp-active'
        ), patch.object(
            routers_sync, 'get_conversation_playback_signed_url', return_value=None
        ), patch.object(
            routers_sync.playback_build, 'build_conversation_playback_artifact', mock_build
        ), patch.object(
            routers_sync.playback_build, 'upload_conversation_playback_artifact', mock_upload
        ), patch.object(
            routers_sync.conversations_db, 'update_conversation', mock_update
        ):

            resp = await routers_sync._run_conversation_merge_job(payload, task_retry_count=0)

        assert resp.status_code == 200
        assert b'"status":"done"' in resp.body
        mock_build.assert_called_once()
        mock_upload.assert_called_once()
        mock_update.assert_called_once()

    @pytest.mark.anyio
    async def test_v2_upload_fence_retries_instead_of_escaping(self):
        """A destructive-operation fence on the artifact upload is a retry, not a crash."""
        from database.legal_holds import DestructiveOperationInProgress

        active_conv = _make_conversation(deleted=False, conversation_id='conv-active')
        payload = {
            'schema_version': 2,
            'uid': 'user-1',
            'conversation_id': 'conv-active',
            'fingerprint': 'fp-active',
        }
        mock_upload = MagicMock(
            side_effect=DestructiveOperationInProgress('external data write blocked by destructive operation')
        )
        mock_update = MagicMock()
        mock_unavailable = MagicMock()

        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db, 'get_conversation', return_value=active_conv
        ), patch.object(
            routers_sync.sync_playback, 'conversation_merge_fingerprint', return_value='fp-active'
        ), patch.object(
            routers_sync, 'get_conversation_playback_signed_url', return_value=None
        ), patch.object(
            routers_sync.playback_build,
            'build_conversation_playback_artifact',
            return_value=(b'fake_mp3', [{'len': 1.0, 'wall_offset': 0.0}]),
        ), patch.object(
            routers_sync.playback_build, 'upload_conversation_playback_artifact', mock_upload
        ), patch.object(
            routers_sync.conversations_db, 'update_conversation', mock_update
        ), patch.object(
            routers_sync, 'mark_conversation_playback_unavailable', mock_unavailable
        ), patch.object(
            routers_sync, 'get_sync_tasks_max_attempts', return_value=5
        ):
            resp = await routers_sync._run_conversation_merge_job(payload, task_retry_count=0)

        assert resp.status_code == 500
        assert b'"status":"retry"' in resp.body
        mock_update.assert_not_called()
        mock_unavailable.assert_not_called()

    @pytest.mark.anyio
    async def test_v2_upload_fence_marker_fence_returns_failed_final(self, monkeypatch, caplog):
        """The real unavailable marker is fenced. That second fence is not a crash."""
        active_conv = _make_conversation(deleted=False, conversation_id='conv-active')
        payload = {
            'schema_version': 2,
            'uid': 'user-1',
            'conversation_id': 'conv-active',
            'fingerprint': 'fp-active',
        }
        fence_uids, uploads = _install_real_gcs_write_fence(monkeypatch)

        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db, 'get_conversation', return_value=active_conv
        ), patch.object(
            routers_sync.sync_playback, 'conversation_merge_fingerprint', return_value='fp-active'
        ), patch.object(
            routers_sync.playback_build,
            'build_conversation_playback_artifact',
            return_value=(b'fake_mp3', [{'len': 1.0, 'wall_offset': 0.0}]),
        ), patch.object(
            routers_sync, 'get_sync_tasks_max_attempts', return_value=1
        ), caplog.at_level(
            logging.INFO, logger='routers.sync'
        ):
            resp = await routers_sync._run_conversation_merge_job(payload, task_retry_count=0)

        assert resp.status_code == 200
        assert b'"status":"failed_final"' in resp.body
        _assert_marker_fence_classified(caplog, fence_uids, uploads)


class TestV1SingleFileAudioMergeTombstoneGuard:
    """Tests for run_audio_merge_job (schema_version != 2 legacy) tombstone handling."""

    class _FakeRequest:
        def __init__(self, payload: dict):
            self._payload = payload

        async def json(self):
            return self._payload

    @pytest.mark.anyio
    async def test_v1_merge_drops_soft_deleted_conversation(self):
        """Legacy merge must drop and ack when conversation is soft-deleted."""
        deleted_conv = _make_conversation(deleted=True, conversation_id='conv-del-v1')
        payload = {
            'uid': 'user-1',
            'conversation_id': 'conv-del-v1',
            'audio_file_id': 'af1',
            'timestamps': [100.0],
        }
        mock_build = MagicMock()

        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db, 'get_conversation', return_value=deleted_conv
        ), patch.object(
            routers_sync.sync_playback, 'build_playback_artifact', mock_build
        ):

            resp = await routers_sync.run_audio_merge_job(self._FakeRequest(payload), task_retry_count=0)

        assert resp.status_code == 200
        assert b'"status":"dropped"' in resp.body
        assert b'"reason":"deleted_conversation"' in resp.body
        mock_build.assert_not_called()

    @pytest.mark.anyio
    async def test_v1_merge_drops_nonexistent_conversation(self):
        """Legacy merge must drop and ack when conversation does not exist."""
        payload = {
            'uid': 'user-1',
            'conversation_id': 'conv-nonexistent',
            'audio_file_id': 'af1',
            'timestamps': [100.0],
        }
        mock_build = MagicMock()

        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db, 'get_conversation', return_value=None
        ), patch.object(
            routers_sync.sync_playback, 'build_playback_artifact', mock_build
        ):

            resp = await routers_sync.run_audio_merge_job(self._FakeRequest(payload), task_retry_count=0)

        assert resp.status_code == 200
        assert b'"status":"dropped"' in resp.body
        assert b'"reason":"deleted_conversation"' in resp.body
        mock_build.assert_not_called()

    @pytest.mark.anyio
    async def test_v1_upload_fence_retries_instead_of_escaping(self, monkeypatch):
        """A destructive-operation fence on the v1 artifact upload is a retry, not a crash."""
        active_conv = _make_conversation(deleted=False, conversation_id='conv-active')
        payload = {
            'uid': 'user-1',
            'conversation_id': 'conv-active',
            'audio_file_id': 'af1',
            'timestamps': [100.0],
        }
        fence_uids, uploads = _install_real_gcs_write_fence(monkeypatch)

        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db, 'get_conversation', return_value=active_conv
        ), patch.object(
            routers_sync.sync_playback, 'build_playback_artifact', return_value=b'fake_mp3'
        ), patch.object(
            routers_sync, 'get_sync_tasks_max_attempts', return_value=5
        ):
            resp = await routers_sync.run_audio_merge_job(self._FakeRequest(payload), task_retry_count=0)

        assert resp.status_code == 500
        assert b'"status":"retry"' in resp.body
        assert fence_uids == ['user-1']
        assert uploads == []

    @pytest.mark.anyio
    async def test_v1_upload_fence_marker_fence_returns_failed_final(self, monkeypatch, caplog):
        """The real v1 unavailable marker is fenced. That second fence is not a crash."""
        active_conv = _make_conversation(deleted=False, conversation_id='conv-active')
        payload = {
            'uid': 'user-1',
            'conversation_id': 'conv-active',
            'audio_file_id': 'af1',
            'timestamps': [100.0],
        }
        fence_uids, uploads = _install_real_gcs_write_fence(monkeypatch)

        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db, 'get_conversation', return_value=active_conv
        ), patch.object(
            routers_sync.sync_playback, 'build_playback_artifact', return_value=b'fake_mp3'
        ), patch.object(
            routers_sync, 'get_sync_tasks_max_attempts', return_value=1
        ), caplog.at_level(
            logging.INFO, logger='routers.sync'
        ):
            resp = await routers_sync.run_audio_merge_job(self._FakeRequest(payload), task_retry_count=0)

        assert resp.status_code == 200
        assert b'"status":"failed_final"' in resp.body
        _assert_marker_fence_classified(caplog, fence_uids, uploads)


class TestFencedUnavailableMarkerKeepsTheTask:
    """A drop verdict whose marker is fenced must not consume the named task.

    Acking leaves /urls pending behind the task's tombstone, so the handler
    defers or retries while attempts remain, and acks only on the last one.
    """

    _v1_payload = {'uid': 'user-1', 'conversation_id': 'conv-active', 'audio_file_id': 'af1', 'timestamps': [100.0]}

    async def _run_v1_chunks_missing(self, monkeypatch, *, max_attempts, enqueue):
        _install_real_gcs_write_fence(monkeypatch)
        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db,
            'get_conversation',
            return_value=_make_conversation(conversation_id='conv-active'),
        ), patch.object(
            routers_sync.sync_playback, 'build_playback_artifact', side_effect=FileNotFoundError('chunk')
        ), patch.object(
            routers_sync, 'get_sync_tasks_max_attempts', return_value=max_attempts
        ), patch.object(
            routers_sync, 'enqueue_audio_merge_job_deferred', enqueue
        ):
            return await routers_sync.run_audio_merge_job(
                TestV1SingleFileAudioMergeTombstoneGuard._FakeRequest(dict(self._v1_payload)), task_retry_count=0
            )

    @pytest.mark.anyio
    async def test_v1_chunks_missing_defers_when_the_marker_is_fenced(self, monkeypatch):
        enqueue = MagicMock()
        resp = await self._run_v1_chunks_missing(monkeypatch, max_attempts=5, enqueue=enqueue)

        assert resp.status_code == 200
        assert b'"status":"deferred"' in resp.body
        assert enqueue.call_args.args[0]['destructive_deferrals'] == 1

    @pytest.mark.anyio
    async def test_v1_chunks_missing_retries_when_the_deferral_cannot_be_enqueued(self, monkeypatch):
        enqueue = MagicMock(side_effect=RuntimeError('queue unavailable'))
        resp = await self._run_v1_chunks_missing(monkeypatch, max_attempts=5, enqueue=enqueue)

        assert resp.status_code == 503
        assert b'"status":"retry"' in resp.body

    @pytest.mark.anyio
    async def test_v1_chunks_missing_acks_on_the_last_attempt(self, monkeypatch):
        enqueue = MagicMock(side_effect=RuntimeError('queue unavailable'))
        resp = await self._run_v1_chunks_missing(monkeypatch, max_attempts=1, enqueue=enqueue)

        assert resp.status_code == 200
        assert b'"reason":"chunks_missing"' in resp.body

    @pytest.mark.anyio
    async def test_v2_chunks_missing_retries_when_the_marker_is_fenced(self, monkeypatch):
        _install_real_gcs_write_fence(monkeypatch)
        payload = {'schema_version': 2, 'uid': 'user-1', 'conversation_id': 'conv-active', 'fingerprint': 'fp-active'}
        with patch.object(routers_sync, 'try_acquire_job_run_lock', return_value='token-1'), patch.object(
            routers_sync, 'release_job_run_lock'
        ), patch.object(routers_sync, 'should_skip_background_account_mutation', return_value=False), patch.object(
            routers_sync.conversations_db,
            'get_conversation',
            return_value=_make_conversation(conversation_id='conv-active'),
        ), patch.object(
            routers_sync.sync_playback, 'conversation_merge_fingerprint', return_value='fp-active'
        ), patch.object(
            routers_sync.playback_build, 'build_conversation_playback_artifact', side_effect=FileNotFoundError('chunk')
        ), patch.object(
            routers_sync, 'get_sync_tasks_max_attempts', return_value=5
        ), patch.object(
            routers_sync, 'enqueue_audio_merge_job_deferred', MagicMock(side_effect=RuntimeError('queue unavailable'))
        ):
            resp = await routers_sync._run_conversation_merge_job(payload, task_retry_count=0)

        assert resp.status_code == 503
        assert b'"status":"retry"' in resp.body
