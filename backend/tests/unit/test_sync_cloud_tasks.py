"""
Tests for Cloud Tasks dispatch of the v2 sync pipeline.

Covers the new primitives in database/sync_jobs.py (run lock, queued-reset,
processed-segment ledger, metering once-guards), the OIDC verification in
utils/cloud_tasks.py, and the structural contract of the /v2/sync-jobs/run
handler in routers/sync.py.
"""

from types import SimpleNamespace

from routers import (
    enrichment as real_enrichment_adapter,
)  # noqa: F401 - retain the canonical adapter across package stubs
from utils.batch_pipeline import upload_entitlement as real_upload_entitlement  # noqa: F401 - CPU boundary dependency

from utils.sync import size_telemetry  # noqa: F401 - retain real scoped telemetry across legacy package stubs
from utils.other import owned_paths  # noqa: F401 - retain real scratch guard across legacy package stubs
from models import conversation_continuity  # noqa: F401 - retain pure policy across legacy package stubs
from utils import dream_vocabulary  # noqa: F401 - retain shared keyterms across legacy package stubs
from utils import firestore_document_size  # noqa: F401 - retain pure size estimate across legacy package stubs
from utils import manual_speaker_assignments  # noqa: F401 - retain pure policy across legacy package stubs
from utils.stt import pod_drain  # noqa: F401 - retain the process drain marker across legacy package stubs
from utils.stt import speaker_identity  # noqa: F401 - retain allocator across legacy package stubs
from utils.stt import sync_speaker_evidence  # noqa: F401 - retain pure evidence policy across legacy package stubs
from utils.stt import voiceprints  # noqa: F401 - retain pure voiceprint policy across legacy package stubs
from utils.stt import allowance_session  # noqa: F401 - retain operation scopes across legacy package stubs
from utils.stt import allowance_watch  # noqa: F401 - retain observer metrics across legacy package stubs
from utils.observability import speaker_identification  # noqa: F401 - retain telemetry across legacy package stubs
from utils.observability import sync_phases  # noqa: F401 - retain aggregate telemetry across legacy package stubs

import asyncio
import hashlib
import json
import logging
import os
import sys
import time
import types
import unittest
import unittest.mock
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
import pytest

# Keep additive batch imports real before legacy fixtures replace package roots.
from utils.batch_pipeline import intake as _batch_intake  # noqa: F401
from utils.batch_pipeline import live_projection as _batch_live_projection  # noqa: F401
from utils.batch_pipeline import early_session_conflict as _early_session_conflict  # noqa: F401
from utils.batch_pipeline import live_upload as _batch_live_upload  # noqa: F401
from routers import batch_pipeline as _batch_router  # noqa: F401
from models import sync_job_status as _sync_job_status  # noqa: F401

BACKEND_DIR = os.path.join(os.path.dirname(__file__), '..', '..')


@pytest.fixture(autouse=True)
def legacy_production_keys(monkeypatch):
    # This suite asserts the existing production Redis key contract.
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')


async def _passthrough_async_resolve_geolocation(geolocation):
    """Identity stub for utils.conversations.location: the real resolver returns its input on a miss."""
    return geolocation


def _load_module_with_stubs(relative_path, module_name, stubs):
    """Load a backend module with selected imports stubbed in sys.modules."""
    import importlib.util

    saved = {}
    for mod, mock in stubs.items():
        saved[mod] = sys.modules.get(mod)
        sys.modules[mod] = mock
    try:
        spec = importlib.util.spec_from_file_location(module_name, os.path.join(BACKEND_DIR, relative_path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        for mod, original in saved.items():
            if original is None:
                sys.modules.pop(mod, None)
            else:
                sys.modules[mod] = original


def _load_sync_jobs(redis_client=None):
    mock_redis = MagicMock() if redis_client is None else redis_client
    if redis_client is None:
        # Most primitive tests use a lightweight Redis mock. Model the new
        # tokenless raw-CAS boundary here while leaving all other Lua scripts
        # configurable through their explicit ``return_value`` fixtures.
        def _default_eval(script, key_count, *args):
            if key_count == 1 and 'raw_job ~= ARGV[1]' in script:
                _key, expected_raw, next_raw, _ttl_seconds = args
                current_raw = mock_redis.get.return_value
                if not current_raw:
                    return [b'missing_job']
                current_text = current_raw.decode('utf-8') if isinstance(current_raw, bytes) else str(current_raw)
                if current_text != expected_raw:
                    return [b'conflict', current_raw]
                return [b'applied', next_raw]
            return mock_redis.eval.return_value

        mock_redis.eval.side_effect = _default_eval
    module = _load_module_with_stubs(
        os.path.join('database', 'sync_jobs.py'),
        'sync_jobs_under_test',
        {
            'database': MagicMock(),
            'database.redis_db': MagicMock(r=mock_redis),
        },
    )
    return module, mock_redis


def _seed_fenced_job(redis_client, sync_jobs, job_id, job, *, owner=None, ttl_seconds=12_345):
    redis_client.set(
        f'{sync_jobs.JOB_KEY_PREFIX}{job_id}',
        json.dumps(job, separators=(',', ':')),
        ex=ttl_seconds,
    )
    if owner is not None:
        redis_client.set(
            f'{sync_jobs.RUN_LOCK_KEY_PREFIX}{job_id}',
            owner,
            ex=sync_jobs.RUN_LOCK_TTL_SECONDS,
        )


class _ConflictInjectingRedis(fakeredis.FakeRedis):
    """Runs a competing raw write immediately before selected CAS attempts."""

    def __init__(self, conflicts):
        super().__init__()
        self.conflicts_remaining = conflicts
        self.eval_calls = 0

    def eval(self, script, numkeys, *args, **kwargs):
        self.eval_calls += 1
        if self.conflicts_remaining:
            self.conflicts_remaining -= 1
            job_key = args[1]
            raw_job = super().get(job_key)
            if raw_job is not None:
                job = json.loads(raw_job)
                job['concurrent_writes'] = job.get('concurrent_writes', 0) + 1
                super().set(job_key, json.dumps(job, separators=(',', ':')), ex=12_345)
        return super().eval(script, numkeys, *args, **kwargs)


# ---------------------------------------------------------------------------
# Run lock
# ---------------------------------------------------------------------------


class TestJobRunLock:
    def test_acquire_returns_token_when_free(self):
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.set.return_value = True
        token = sync_jobs.try_acquire_job_run_lock('job-1')
        assert token
        args, kwargs = mock_redis.set.call_args
        assert args[0] == 'sync_job_lock:job-1'
        assert kwargs['nx'] is True
        assert kwargs['ex'] == sync_jobs.RUN_LOCK_TTL_SECONDS

    def test_acquire_returns_none_when_held(self):
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.set.return_value = None
        assert sync_jobs.try_acquire_job_run_lock('job-1') is None

    def test_acquire_fails_closed_on_redis_error(self):
        """A Redis outage must block execution, never allow duplicate runs."""
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.set.side_effect = ConnectionError('redis down')
        with pytest.raises(ConnectionError):
            sync_jobs.try_acquire_job_run_lock('job-1')

    def test_sync_acquire_issues_an_epoch_bearing_token(self):
        """Sync workers need a monotonic epoch, unlike generic task locks."""
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.eval.return_value = [b'1', b'7:uuid-token', b'7']

        token = sync_jobs.try_acquire_sync_job_run_lock('job-1')

        assert token == '7:uuid-token'
        assert sync_jobs.get_sync_job_run_lock_epoch(token) == 7
        args = mock_redis.eval.call_args.args
        assert args[1] == 2
        assert args[2:4] == ('sync_job_lock:job-1', 'sync_job_lock_epoch:job-1')

    def test_sync_acquire_returns_none_when_held(self):
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.eval.return_value = [b'0']

        assert sync_jobs.try_acquire_sync_job_run_lock('job-1') is None

    def test_release_is_compare_and_delete(self):
        sync_jobs, mock_redis = _load_sync_jobs()
        sync_jobs.release_job_run_lock('job-1', 'tok')
        args = mock_redis.eval.call_args[0]
        assert args[1] == 1
        assert args[2] == 'sync_job_lock:job-1'
        assert args[3] == 'tok'

    def test_release_swallows_redis_errors(self):
        """Failed release just lets the TTL expire — must not raise."""
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.eval.side_effect = ConnectionError('redis down')
        sync_jobs.release_job_run_lock('job-1', 'tok')

    def test_renew_compare_and_expire_succeeds_for_owner(self):
        """A renewal must atomically prove ownership before extending the TTL."""
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.eval.return_value = 1

        assert sync_jobs.renew_job_run_lock('job-1', 'tok') is True

        args = mock_redis.eval.call_args[0]
        assert args[1] == 1
        assert args[2] == 'sync_job_lock:job-1'
        assert args[3] == 'tok'
        assert args[4] == sync_jobs.RUN_LOCK_TTL_SECONDS
        assert 'expire' in args[0]

    def test_renew_does_not_extend_another_owner(self):
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.eval.return_value = 0

        assert sync_jobs.renew_job_run_lock('job-1', 'stale-token') is False

    def test_renew_surfaces_redis_error(self):
        """A caller must not mistake an unavailable lease store for a renewal."""
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.eval.side_effect = ConnectionError('redis down')

        with pytest.raises(ConnectionError):
            sync_jobs.renew_job_run_lock('job-1', 'tok')

    def test_lock_ttl_exceeds_handler_timeout(self):
        """Invariant: a run-lock can never expire under a live run (request
        timeout HTTP_SYNC_JOBS_RUN_TIMEOUT=1500 < lock TTL)."""
        sync_jobs, _ = _load_sync_jobs()
        assert sync_jobs.RUN_LOCK_TTL_SECONDS > 1500
        assert 0 < sync_jobs.RUN_LOCK_HEARTBEAT_SECONDS < sync_jobs.STALE_THRESHOLD_SECONDS
        assert sync_jobs.STALE_THRESHOLD_SECONDS < sync_jobs.RUN_LOCK_TTL_SECONDS
        assert 0 < sync_jobs.RUN_LOCK_RENEWAL_SAFETY_SECONDS < sync_jobs.RUN_LOCK_TTL_SECONDS


# ---------------------------------------------------------------------------
# Token-fenced job mutation
# ---------------------------------------------------------------------------


class TestFencedJobMutations:
    def test_update_uses_raw_cas_and_refreshes_normal_job_retention(self):
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.get.return_value = b'{"job_id":"job-1","status":"queued"}'
        mock_redis.eval.return_value = [b'applied', b'{"job_id":"job-1","status":"processing"}']

        mutation = sync_jobs.fenced_update_sync_job('job-1', 'owner-a', {'status': 'processing'}, now=123.0)

        assert mutation.applied is True
        assert mutation.job == {'job_id': 'job-1', 'status': 'processing'}
        (
            script,
            key_count,
            lock_key,
            job_key,
            token,
            expected_raw,
            next_raw,
            ttl_seconds,
        ) = mock_redis.eval.call_args.args
        assert key_count == 2
        assert lock_key == 'sync_job_lock:job-1'
        assert job_key == 'sync_job:job-1'
        assert token == 'owner-a'
        assert expected_raw == '{"job_id":"job-1","status":"queued"}'
        assert json.loads(next_raw) == {'job_id': 'job-1', 'status': 'processing', 'updated_at': 123.0}
        assert ttl_seconds == sync_jobs.JOB_TTL_SECONDS
        assert "'EX'" in script
        assert 'cjson' not in script.lower()

    def test_current_owner_cannot_update_an_already_terminal_job(self):
        """Cleanup after a terminal CAS cannot resurrect that job, even with its token."""
        redis_client = fakeredis.FakeRedis()
        sync_jobs, _ = _load_sync_jobs(redis_client)
        _seed_fenced_job(
            redis_client,
            sync_jobs,
            'job-1',
            {'job_id': 'job-1', 'status': 'partial_failure', 'result': {'failed_segments': 1}},
            owner='owner-a',
        )
        before = redis_client.get('sync_job:job-1')

        mutation = sync_jobs.fenced_update_sync_job(
            'job-1', 'owner-a', {'status': 'queued', 'last_error': 'must not reset'}, now=123.0
        )

        assert mutation.outcome is sync_jobs.FencedSyncJobMutationOutcome.INVALID_STATE
        assert mutation.applied is False
        assert redis_client.get('sync_job:job-1') == before

    def test_real_raw_cas_preserves_nested_empty_arrays_and_refreshes_ttl(self):
        redis_client = fakeredis.FakeRedis()
        sync_jobs, _ = _load_sync_jobs(redis_client)
        nested_empty_arrays = {
            'top_level': [],
            'nested': {'inner': [], 'mixed': [[], {'also_empty': []}]},
        }
        _seed_fenced_job(
            redis_client,
            sync_jobs,
            'job-1',
            {'job_id': 'job-1', 'status': 'queued', 'result': nested_empty_arrays},
            owner='owner-a',
            ttl_seconds=10,
        )

        mutation = sync_jobs.fenced_update_sync_job('job-1', 'owner-a', {'status': 'processing'}, now=123.0)

        assert mutation.applied is True
        stored = json.loads(redis_client.get('sync_job:job-1'))
        assert stored['result'] == nested_empty_arrays
        assert redis_client.ttl('sync_job:job-1') >= sync_jobs.JOB_TTL_SECONDS - 1
        assert 'cjson' not in sync_jobs._FENCED_JOB_MUTATION_SCRIPT.lower()

    def test_concurrent_raw_write_is_rebased_before_fenced_update_applies(self):
        redis_client = _ConflictInjectingRedis(conflicts=1)
        sync_jobs, _ = _load_sync_jobs(redis_client)
        _seed_fenced_job(
            redis_client,
            sync_jobs,
            'job-1',
            {'job_id': 'job-1', 'status': 'queued', 'result': {'segments': []}},
            owner='owner-a',
        )

        mutation = sync_jobs.fenced_update_sync_job('job-1', 'owner-a', {'status': 'processing'}, now=124.0)

        assert mutation.applied is True
        assert mutation.job['concurrent_writes'] == 1
        assert mutation.job['status'] == 'processing'
        assert mutation.job['result']['segments'] == []
        assert redis_client.eval_calls == 2

    def test_conflicts_are_bounded_and_return_conflict_without_publishing_update(self):
        redis_client = _ConflictInjectingRedis(conflicts=3)
        sync_jobs, _ = _load_sync_jobs(redis_client)
        _seed_fenced_job(
            redis_client,
            sync_jobs,
            'job-1',
            {'job_id': 'job-1', 'status': 'queued'},
            owner='owner-a',
        )

        mutation = sync_jobs.fenced_update_sync_job('job-1', 'owner-a', {'status': 'processing'}, now=125.0)

        assert mutation.outcome is sync_jobs.FencedSyncJobMutationOutcome.CONFLICT
        assert mutation.applied is False
        assert redis_client.eval_calls == sync_jobs._FENCED_JOB_MUTATION_MAX_RETRIES
        assert json.loads(redis_client.get('sync_job:job-1'))['status'] == 'queued'

    def test_durable_ledger_finalizer_converges_a_current_queued_retry(self):
        """A durable-ledger recovery may finish the queued retry that owns its new lease."""
        redis_client = fakeredis.FakeRedis()
        sync_jobs, _ = _load_sync_jobs(redis_client)
        job_id = 'job-queued-recovery'
        _seed_fenced_job(
            redis_client,
            sync_jobs,
            job_id,
            {'job_id': job_id, 'status': 'queued', 'lane': 'fresh', 'result': None},
            owner='2:recovery-owner',
        )
        result = {'total_segments': 1, 'failed_segments': 0, 'speech_detected_no_text': True}

        ordinary = sync_jobs.fenced_finalize_sync_job(job_id, '2:recovery-owner', result, now=101.0)
        assert ordinary.outcome is sync_jobs.FencedSyncJobMutationOutcome.INVALID_STATE

        converged = sync_jobs.fenced_finalize_sync_job_from_durable_ledger(
            job_id,
            '2:recovery-owner',
            result,
            now=102.0,
        )
        assert converged.applied is True
        assert converged.job['status'] == 'completed'
        assert converged.job['result']['speech_detected_no_text'] is True

    def test_fenced_update_reports_missing_owner_and_missing_job_without_writing(self):
        redis_client = fakeredis.FakeRedis()
        sync_jobs, _ = _load_sync_jobs(redis_client)
        _seed_fenced_job(
            redis_client,
            sync_jobs,
            'job-without-owner',
            {'job_id': 'job-without-owner', 'status': 'processing'},
        )
        before = redis_client.get('sync_job:job-without-owner')

        missing_owner = sync_jobs.fenced_update_sync_job(
            'job-without-owner', 'owner-a', {'status': 'failed'}, now=300.0
        )
        assert missing_owner.outcome is sync_jobs.FencedSyncJobMutationOutcome.MISSING_OWNER
        assert redis_client.get('sync_job:job-without-owner') == before

        redis_client.set('sync_job_lock:missing-job', 'owner-a', ex=sync_jobs.RUN_LOCK_TTL_SECONDS)
        missing_job = sync_jobs.fenced_update_sync_job('missing-job', 'owner-a', {'status': 'failed'}, now=301.0)
        assert missing_job.outcome is sync_jobs.FencedSyncJobMutationOutcome.MISSING_JOB

    def test_processed_segment_marker_requires_current_owner(self):
        redis_client = fakeredis.FakeRedis()
        sync_jobs, _ = _load_sync_jobs(redis_client)
        _seed_fenced_job(
            redis_client,
            sync_jobs,
            'job-1',
            {'job_id': 'job-1', 'status': 'processing'},
            owner='owner-a',
        )

        applied = sync_jobs.add_processed_segment_if_run_owner('job-1', 'owner-a', 'segments/one.wav')
        assert applied.applied is True
        assert redis_client.smembers('sync_job_segments:job-1') == {b'segments/one.wav'}
        assert redis_client.ttl('sync_job_segments:job-1') >= sync_jobs.JOB_TTL_SECONDS - 1

        redis_client.set('sync_job_lock:job-1', 'owner-b', ex=sync_jobs.RUN_LOCK_TTL_SECONDS)
        stale = sync_jobs.add_processed_segment_if_run_owner('job-1', 'owner-a', 'segments/two.wav')
        assert stale.outcome is sync_jobs.FencedSyncJobMutationOutcome.STALE_OWNER
        assert redis_client.smembers('sync_job_segments:job-1') == {b'segments/one.wav'}


# ---------------------------------------------------------------------------
# Legacy raw-CAS terminal monotonicity
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Finalization diagnostics
# ---------------------------------------------------------------------------


class TestFinalizationDiagnostics:
    def test_diagnostic_kwargs_are_bounded_and_never_stored(self, caplog):
        """Logging-only kwargs collapse to closed tokens and never reach the job doc."""
        redis_client = fakeredis.FakeRedis()
        sync_jobs, _ = _load_sync_jobs(redis_client)
        job_id = 'job-diag'
        _seed_fenced_job(
            redis_client,
            sync_jobs,
            job_id,
            {
                'job_id': job_id,
                'status': 'processing',
                'ledger_fence_mode': 'legacy',
                'result': None,
                'failed_segments': 0,
            },
        )

        with caplog.at_level(logging.INFO):
            finalized = sync_jobs.finalize_sync_job(
                job_id,
                {'failed_segments': 0, 'total_segments': 1, 'errors': [], 'outcome': 'success'},
                attempt_ref='uid-leaked-abc123',
                failure_phase='/tmp/private/audio.wav',
                failure_class='user-uid-abc123 detail',
                failure_subtype='uid-leaked-abc123',
            )

        assert finalized is not None
        record = next(r for r in caplog.records if 'event=sync_transcription_job_finalized' in r.getMessage())
        message = record.getMessage()
        assert 'job_ref=none' in message
        assert 'attempt_ref=none' in message
        assert 'failure_phase=unknown' in message
        assert 'failure_class=OtherException' in message
        assert 'failure_subtype=other' in message
        for leaked in ('uid-leaked-abc123', '/tmp/private/audio.wav', 'user-uid-abc123'):
            assert leaked not in message
        stored = sync_jobs.get_sync_job(job_id)
        for diagnostic in ('attempt_ref', 'failure_phase', 'failure_class', 'failure_subtype'):
            assert diagnostic not in stored['result']

    def test_diagnostic_kwargs_survive_closed_tokens_and_non_str(self, caplog):
        redis_client = fakeredis.FakeRedis()
        sync_jobs, _ = _load_sync_jobs(redis_client)
        job_id = str(uuid.uuid4())
        attempt_ref = uuid.uuid4().hex
        _seed_fenced_job(
            redis_client,
            sync_jobs,
            job_id,
            {
                'job_id': job_id,
                'status': 'processing',
                'ledger_fence_mode': 'legacy',
                'result': None,
                'failed_segments': 1,
            },
        )

        with caplog.at_level(logging.INFO):
            sync_jobs.finalize_sync_job(
                job_id,
                {
                    'failed_segments': 1,
                    'total_segments': 2,
                    'errors': ['stt_timeout'],
                    'outcome': 'upstream_error',
                },
                attempt_ref=attempt_ref,
                failure_phase='provider_call',
                failure_class='TimeoutError',
                failure_subtype='provenance_mismatch',
            )
            sync_jobs._log_sync_job_finalized(
                finalized={'lane': 'fresh'},
                result={'outcome': 'success', 'provider': 'deepgram', 'model': 'nova-3'},
                status='completed',
                total=0,
                failed=0,
                job_id=job_id,
                attempt_ref=42,
                failure_phase=object(),
                failure_class=object(),
                failure_subtype=object(),
            )

        records = [r.getMessage() for r in caplog.records if 'event=sync_transcription_job_finalized' in r.getMessage()]
        assert f'job_ref={sync_jobs.bounded_correlation_ref(job_id)}' in records[0]
        assert f'attempt_ref={sync_jobs.bounded_correlation_ref(attempt_ref)}' in records[0]
        assert 'failure_phase=provider_call' in records[0]
        assert 'failure_class=TimeoutError' in records[0]
        assert 'failure_subtype=provenance_mismatch' in records[0]
        assert 'failure_phase=unknown' in records[1]
        assert 'failure_class=OtherException' in records[1]
        assert 'failure_subtype=other' in records[1]
        assert 'attempt_ref=none' in records[1]


# ---------------------------------------------------------------------------
# Queued-reset, ledger, once-guards
# ---------------------------------------------------------------------------


class TestRetryPrimitives:
    def test_terminal_statuses(self):
        sync_jobs, _ = _load_sync_jobs()
        assert set(sync_jobs.TERMINAL_STATUSES) == {'completed', 'partial_failure', 'failed'}

    def test_processed_segment_ledger_roundtrip(self):
        sync_jobs, mock_redis = _load_sync_jobs()
        sync_jobs.add_processed_segment('job-1', 'syncing/u/job-1/seg_1.wav')
        mock_redis.sadd.assert_called_once_with('sync_job_segments:job-1', 'syncing/u/job-1/seg_1.wav')
        mock_redis.expire.assert_called_once()

        mock_redis.smembers.return_value = {b'a.wav', 'b.wav'}
        assert sync_jobs.get_processed_segments('job-1') == {'a.wav', 'b.wav'}

    def test_ledger_fails_open(self):
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.sadd.side_effect = ConnectionError('redis down')
        sync_jobs.add_processed_segment('job-1', 'x.wav')  # must not raise
        mock_redis.smembers.side_effect = ConnectionError('redis down')
        assert sync_jobs.get_processed_segments('job-1') == set()

    def test_try_mark_once_first_and_second_call(self):
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.set.return_value = True
        assert sync_jobs.try_mark_once('job-1', 'speech_ms') is True
        mock_redis.set.return_value = None
        assert sync_jobs.try_mark_once('job-1', 'speech_ms') is False

    def test_try_mark_once_fails_open(self):
        """Metering guard prefers occasional double-count over never counting."""
        sync_jobs, mock_redis = _load_sync_jobs()
        mock_redis.set.side_effect = ConnectionError('redis down')
        assert sync_jobs.try_mark_once('job-1', 'usage') is True


# ---------------------------------------------------------------------------
# OIDC verification (utils/cloud_tasks.py)
# ---------------------------------------------------------------------------


def _load_cloud_tasks():
    tasks_v2_mock = MagicMock()
    return _load_module_with_stubs(
        os.path.join('utils', 'cloud_tasks.py'),
        'cloud_tasks_under_test',
        {'google.cloud.tasks_v2': tasks_v2_mock},
    )


def _valid_sync_task_payload(**overrides):
    payload = {key: None for key in _load_cloud_tasks().SYNC_JOB_TASK_PAYLOAD_KEYS}
    payload.update(
        {
            'schema_version': 1,
            'job_id': 'job-1',
            'uid': 'uid-1',
            'raw_blob_paths': ['gs://bucket/job-1.opus'],
            'source': 'omi',
            'should_lock': False,
            'lane': 'fresh',
        }
    )
    payload.update(overrides)
    return payload


def _request_with(headers: dict):
    request = MagicMock()
    request.headers = headers
    return request


OIDC_ENV = {
    'SYNC_TASKS_HANDLER_URL': 'https://backend-sync.example.com/v2/sync-jobs/run',
    'SYNC_TASKS_INVOKER_SA': 'invoker@project.iam.gserviceaccount.com',
}


class TestVerifyCloudTasksOidc:
    def test_env_unset_fails_closed(self):
        """Services not configured as task targets must reject all task traffic."""
        from fastapi import HTTPException

        cloud_tasks = _load_cloud_tasks()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('SYNC_TASKS_HANDLER_URL', None)
            os.environ.pop('SYNC_TASKS_OIDC_AUDIENCE', None)
            os.environ.pop('SYNC_TASKS_INVOKER_SA', None)
            with pytest.raises(HTTPException) as exc:
                cloud_tasks.verify_cloud_tasks_oidc(_request_with({'authorization': 'Bearer x'}))
            assert exc.value.status_code == 403

    def test_missing_bearer_rejected(self):
        from fastapi import HTTPException

        cloud_tasks = _load_cloud_tasks()
        with patch.dict(os.environ, OIDC_ENV):
            with pytest.raises(HTTPException) as exc:
                cloud_tasks.verify_cloud_tasks_oidc(_request_with({}))
            assert exc.value.status_code == 403

    def test_invalid_token_rejected(self):
        from fastapi import HTTPException

        cloud_tasks = _load_cloud_tasks()
        with patch.dict(os.environ, OIDC_ENV):
            with patch.object(cloud_tasks.id_token, 'verify_oauth2_token', side_effect=ValueError('bad')):
                with pytest.raises(HTTPException) as exc:
                    cloud_tasks.verify_cloud_tasks_oidc(_request_with({'authorization': 'Bearer bad'}))
                assert exc.value.status_code == 403

    def test_wrong_identity_rejected(self):
        from fastapi import HTTPException

        cloud_tasks = _load_cloud_tasks()
        claims = {'email': 'attacker@project.iam.gserviceaccount.com', 'email_verified': True}
        with patch.dict(os.environ, OIDC_ENV):
            with patch.object(cloud_tasks.id_token, 'verify_oauth2_token', return_value=claims):
                with pytest.raises(HTTPException) as exc:
                    cloud_tasks.verify_cloud_tasks_oidc(_request_with({'authorization': 'Bearer t'}))
                assert exc.value.status_code == 403

    def test_valid_token_returns_retry_count(self):
        cloud_tasks = _load_cloud_tasks()
        claims = {'email': OIDC_ENV['SYNC_TASKS_INVOKER_SA'], 'email_verified': True}
        headers = {'authorization': 'Bearer t', 'x-cloudtasks-taskretrycount': '3'}
        with patch.dict(os.environ, OIDC_ENV):
            with patch.object(cloud_tasks.id_token, 'verify_oauth2_token', return_value=claims) as verify:
                assert cloud_tasks.verify_cloud_tasks_oidc(_request_with(headers)) == 3
                assert verify.call_args.kwargs['audience'] == OIDC_ENV['SYNC_TASKS_HANDLER_URL']

    def test_enqueue_requires_complete_env(self):
        cloud_tasks = _load_cloud_tasks()
        with patch.dict(os.environ, {}, clear=False):
            for var in ('SYNC_TASKS_PROJECT', 'SYNC_TASKS_LOCATION', 'SYNC_TASKS_QUEUE'):
                os.environ.pop(var, None)
            with pytest.raises(RuntimeError):
                cloud_tasks.enqueue_sync_job(_valid_sync_task_payload(job_id='j'))

    def test_backfill_lane_still_uses_the_main_queue(self):
        # Flag-off is the #10400 contract: every offline upload classifies as
        # backfill, and routing that lane to the bounded recovery worker used
        # to strand recordings for hours. Default-off keeps that behaviour.
        cloud_tasks = _load_cloud_tasks()
        env = {
            'SYNC_BACKFILL_ROUTING_ENABLED': 'false',
            'SYNC_TASKS_QUEUE': 'sync-jobs',
            'SYNC_TASKS_HANDLER_URL': 'https://backend-sync.example.com/v2/sync-jobs/run',
            'SYNC_BACKFILL_TASKS_QUEUE': 'sync-backfill',
            'SYNC_BACKFILL_TASKS_HANDLER_URL': 'https://backend-sync-backfill.example.com/v2/sync-jobs/run',
            'SYNC_BACKFILL_TASKS_OIDC_AUDIENCE': 'https://backend-sync-backfill.example.com/v2/sync-jobs/run',
        }
        payload = _valid_sync_task_payload(lane='backfill')
        with patch.dict(os.environ, env), patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
            cloud_tasks.enqueue_sync_job(payload)

        enqueue.assert_called_once_with(
            'sync-jobs',
            'https://backend-sync.example.com/v2/sync-jobs/run',
            'job-1',
            payload,
        )

    def test_backfill_lane_uses_backfill_queue_when_routing_enabled(self):
        cloud_tasks = _load_cloud_tasks()
        payload = _valid_sync_task_payload(lane='backfill')
        env = {
            'SYNC_BACKFILL_ROUTING_ENABLED': 'true',
            'SYNC_TASKS_QUEUE': 'sync-jobs',
            'SYNC_TASKS_HANDLER_URL': 'https://backend-sync.example.com/v2/sync-jobs/run',
            'SYNC_BACKFILL_TASKS_QUEUE': 'sync-backfill',
            'SYNC_BACKFILL_TASKS_HANDLER_URL': 'https://backend-sync-backfill.example.com/v2/sync-jobs/run',
            'SYNC_BACKFILL_TASKS_OIDC_AUDIENCE': 'https://backend-sync-backfill.example.com/v2/sync-jobs/run',
        }
        with patch.dict(os.environ, env), patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
            cloud_tasks.enqueue_sync_job(payload)

        enqueue.assert_called_once_with(
            'sync-backfill',
            'https://backend-sync-backfill.example.com/v2/sync-jobs/run',
            'job-1',
            payload,
            audience='https://backend-sync-backfill.example.com/v2/sync-jobs/run',
        )

    def test_sequenced_task_uses_epoch_specific_name_on_existing_backfill_queue(self):
        cloud_tasks = _load_cloud_tasks()
        payload = _valid_sync_task_payload(lane='backfill')
        payload['sequencer_epoch'] = 7
        env = {
            'SYNC_BACKFILL_ROUTING_ENABLED': 'true',
            'SYNC_BACKFILL_TASKS_QUEUE': 'sync-backfill',
            'SYNC_BACKFILL_TASKS_HANDLER_URL': 'https://backend-sync-backfill.example.com/v2/sync-jobs/run',
        }
        with patch.dict(os.environ, env), patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
            cloud_tasks.enqueue_sync_job(payload)
        assert enqueue.call_args.args[:3] == (
            'sync-backfill',
            'https://backend-sync-backfill.example.com/v2/sync-jobs/run',
            'job-1-s7',
        )
        with patch.dict(os.environ, env), patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
            cloud_tasks.enqueue_sync_job(payload, dispatch_attempt=2)
            cloud_tasks.enqueue_sync_job(payload, dispatch_attempt=2)
        assert [call.args[2] for call in enqueue.call_args_list] == ['job-1-s7-d2', 'job-1-s7-d2']
        assert all(call.args[3] == payload for call in enqueue.call_args_list)

    @pytest.mark.parametrize('sequencer', ['on', 'off'])
    def test_direct_backfill_newest_gets_earlier_eligibility(self, sequencer):
        cloud_tasks = _load_cloud_tasks()
        env = {
            'SYNC_BACKFILL_ORDER': 'newest',
            'SYNC_BACKFILL_UID_SEQUENCER': sequencer,
            'SYNC_BACKFILL_ROUTING_ENABLED': 'true',
            'SYNC_BACKFILL_TASKS_QUEUE': 'sync-backfill',
            'SYNC_BACKFILL_TASKS_HANDLER_URL': 'https://backend-sync-backfill.example.com/run',
        }
        with patch.dict(os.environ, env), patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
            for age in (3600, 21600):
                cloud_tasks.enqueue_sync_job(
                    _valid_sync_task_payload(lane='backfill', enqueued_at=1000000, recording_age_seconds=age)
                )
            assert all('schedule_at' not in call.kwargs for call in enqueue.call_args_list)
            cloud_tasks.enqueue_sync_job(_valid_sync_task_payload(lane='backfill', sequencer_epoch=1))
            assert 'schedule_at' not in enqueue.call_args.kwargs

    def test_explicit_oldest_cloud_task_is_byte_identical_to_default(self):
        cloud_tasks = _load_cloud_tasks()
        fake = MagicMock()
        fake.queue_path.return_value = 'projects/p/locations/l/queues/sync'
        fake.task_path.return_value = 'projects/p/locations/l/queues/sync/tasks/job-1'
        env = {
            **OIDC_ENV,
            'SYNC_TASKS_PROJECT': 'p',
            'SYNC_TASKS_LOCATION': 'l',
            'SYNC_TASKS_QUEUE': 'sync',
            'SYNC_BACKFILL_ROUTING_ENABLED': 'false',
        }
        payload = _valid_sync_task_payload(lane='backfill')
        with patch.dict(os.environ, env), patch.object(cloud_tasks, '_get_tasks_client', return_value=fake):
            os.environ.pop('SYNC_BACKFILL_ORDER', None)
            cloud_tasks.enqueue_sync_job(payload)
            default = fake.create_task.call_args.kwargs['task']
            os.environ['SYNC_BACKFILL_ORDER'] = 'oldest'
            cloud_tasks.enqueue_sync_job(payload)
            explicit = fake.create_task.call_args.kwargs['task']
            assert type(default).pb(default).SerializeToString(deterministic=True) == type(explicit).pb(
                explicit
            ).SerializeToString(deterministic=True)

    def test_fresh_lane_uses_main_queue_when_backfill_routing_enabled(self):
        cloud_tasks = _load_cloud_tasks()
        payload = _valid_sync_task_payload(lane='fresh')
        env = {
            'SYNC_BACKFILL_ROUTING_ENABLED': 'true',
            'SYNC_TASKS_QUEUE': 'sync-jobs',
            'SYNC_TASKS_HANDLER_URL': 'https://backend-sync.example.com/v2/sync-jobs/run',
            'SYNC_BACKFILL_TASKS_QUEUE': 'sync-backfill',
            'SYNC_BACKFILL_TASKS_HANDLER_URL': 'https://backend-sync-backfill.example.com/v2/sync-jobs/run',
            'SYNC_BACKFILL_TASKS_OIDC_AUDIENCE': 'https://backend-sync-backfill.example.com/v2/sync-jobs/run',
        }
        with patch.dict(os.environ, env), patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
            cloud_tasks.enqueue_sync_job(payload)

        enqueue.assert_called_once_with(
            'sync-jobs',
            'https://backend-sync.example.com/v2/sync-jobs/run',
            'job-1',
            payload,
        )

    def test_backfill_routing_falls_back_to_main_queue_when_env_missing(self):
        cloud_tasks = _load_cloud_tasks()
        payload = _valid_sync_task_payload(lane='backfill')
        env = {
            'SYNC_BACKFILL_ROUTING_ENABLED': 'true',
            'SYNC_TASKS_QUEUE': 'sync-jobs',
            'SYNC_TASKS_HANDLER_URL': 'https://backend-sync.example.com/v2/sync-jobs/run',
            'SYNC_BACKFILL_TASKS_QUEUE': '',
            'SYNC_BACKFILL_TASKS_HANDLER_URL': '',
        }
        with patch.dict(os.environ, env), patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
            cloud_tasks.enqueue_sync_job(payload)

        enqueue.assert_called_once_with(
            'sync-jobs',
            'https://backend-sync.example.com/v2/sync-jobs/run',
            'job-1',
            payload,
        )

    def test_enqueue_rejects_payload_schema_drift_before_cloud_tasks(self):
        cloud_tasks = _load_cloud_tasks()
        payload = _valid_sync_task_payload(unexpected_field='must-not-be-admitted')
        with patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
            with pytest.raises(ValueError, match='durable worker schema'):
                cloud_tasks.enqueue_sync_job(payload)
        enqueue.assert_not_called()

    @pytest.mark.parametrize('sequenced', [False, True])
    def test_enqueue_admits_capture_evidence_claims(self, sequenced):
        # Regression: routers/sync.py adds capture_evidence_claims whenever S1
        # claims parse; the exact-key check raised ValueError and wedged the
        # uid's sequencer for every claims-bearing upload.
        cloud_tasks = _load_cloud_tasks()
        extra = {'sequencer_epoch': 3} if sequenced else {}
        payload = _valid_sync_task_payload(capture_evidence_claims={'a.bin': {'version': 1}}, **extra)
        env = {'SYNC_TASKS_QUEUE': 'sync-jobs', 'SYNC_TASKS_HANDLER_URL': 'https://backend-sync.example.com/run'}
        with patch.dict(os.environ, env), patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
            cloud_tasks.enqueue_sync_job(payload)
        enqueue.assert_called_once()
        assert enqueue.call_args.args[3]['capture_evidence_claims'] == {'a.bin': {'version': 1}}

    def test_payload_key_validator_rejects_missing_core_key_even_with_optional(self):
        cloud_tasks = _load_cloud_tasks()
        payload = _valid_sync_task_payload(capture_evidence_claims={})
        del payload['lane']
        assert not cloud_tasks.sync_job_payload_keys_valid(payload)
        assert not cloud_tasks.sync_job_payload_keys_valid(
            {**_valid_sync_task_payload(), 'sequencer_epoch': 1}, allow_sequenced=False
        )

    @pytest.mark.parametrize('sequenced', [False, True])
    def test_enqueue_admits_frozen_early_capture_receipt_without_requiring_it_for_old_jobs(self, sequenced):
        cloud_tasks = _load_cloud_tasks()
        extra = {'sequencer_epoch': 3} if sequenced else {}
        payload = _valid_sync_task_payload(capture_received_at=1800000000.0, **extra)
        env = {'SYNC_TASKS_QUEUE': 'sync-jobs', 'SYNC_TASKS_HANDLER_URL': 'https://backend-sync.example.com/run'}
        with patch.dict(os.environ, env), patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
            cloud_tasks.enqueue_sync_job(payload)
        assert enqueue.call_args.args[3]['capture_received_at'] == 1800000000.0
        assert cloud_tasks.sync_job_payload_keys_valid(_valid_sync_task_payload(**extra))

    def test_enqueue_account_deletion_task_is_named_by_job_id(self):
        cloud_tasks = _load_cloud_tasks()
        env = {
            'SYNC_TASKS_PROJECT': 'proj',
            'SYNC_TASKS_LOCATION': 'us-central1',
            'ACCOUNT_DELETION_TASKS_QUEUE': 'account-delete',
            'ACCOUNT_DELETION_HANDLER_URL': 'https://backend-sync.example.com/v1/users/account-deletion-wipes/run',
            'SYNC_TASKS_INVOKER_SA': 'invoker@proj.iam.gserviceaccount.com',
        }
        job_hash = hashlib.sha256(b'job-1').hexdigest()[:32]
        task_id = f'account-delete-{job_hash}-abc123'
        with patch.dict(os.environ, env), patch.object(cloud_tasks, 'enqueue_named_task') as enqueue, patch.object(
            cloud_tasks.uuid, 'uuid4', return_value=MagicMock(hex='abc123')
        ):
            cloud_tasks.enqueue_account_deletion_wipe('job-1')
        enqueue.assert_called_once_with(
            'account-delete',
            'https://backend-sync.example.com/v1/users/account-deletion-wipes/run',
            task_id,
            {'job_id': 'job-1'},
            audience='https://backend-sync.example.com/v1/users/account-deletion-wipes/run',
        )

    def test_deferred_account_deletion_task_keeps_the_opaque_job_and_honors_the_schedule(self):
        cloud_tasks = _load_cloud_tasks()
        with patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
            cloud_tasks.enqueue_account_deletion_wipe('job-1', schedule_at=1060)
        assert enqueue.call_count == 1
        assert enqueue.call_args.args[3] == {'job_id': 'job-1'}
        assert enqueue.call_args.kwargs['schedule_at'] == 1060

    def test_account_deletion_oidc_verification_uses_its_handler_audience(self):
        cloud_tasks = _load_cloud_tasks()
        env = {
            'SYNC_TASKS_INVOKER_SA': 'invoker@project.iam.gserviceaccount.com',
            'ACCOUNT_DELETION_HANDLER_URL': 'https://backend-sync.example.com/v1/users/account-deletion-wipes/run',
        }
        claims = {'email': env['SYNC_TASKS_INVOKER_SA'], 'email_verified': True}

        with patch.dict(os.environ, env), patch.object(
            cloud_tasks.id_token, 'verify_oauth2_token', return_value=claims
        ) as verify:
            assert cloud_tasks.verify_account_deletion_cloud_tasks_oidc(
                _request_with({'authorization': 'Bearer t'})
            ) == cloud_tasks.AccountDeletionTaskAuthentication(retry_count=0)

        assert verify.call_args.kwargs['audience'] == env['ACCOUNT_DELETION_HANDLER_URL']

    def test_account_deletion_dispatch_flag_default_inline(self):
        cloud_tasks = _load_cloud_tasks()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('ACCOUNT_DELETION_DISPATCH_MODE', None)
            assert cloud_tasks.is_account_deletion_dispatch_enabled() is False
        with patch.dict(os.environ, {'ACCOUNT_DELETION_DISPATCH_MODE': 'cloud_tasks'}):
            assert cloud_tasks.is_account_deletion_dispatch_enabled() is True

    def test_account_deletion_startup_guard_rejects_inline_or_incomplete_prod_config(self):
        cloud_tasks = _load_cloud_tasks()
        complete_prod_env = {
            'OMI_ENV_STAGE': 'prod',
            'ACCOUNT_DELETION_DISPATCH_MODE': 'cloud_tasks',
            'SYNC_TASKS_PROJECT': 'proj',
            'SYNC_TASKS_LOCATION': 'us-central1',
            'SYNC_TASKS_INVOKER_SA': 'invoker@proj.iam.gserviceaccount.com',
            'SYNC_TASKS_HANDLER_URL': 'https://backend-sync.example.com/v2/sync-jobs/run',
            'ACCOUNT_DELETION_TASKS_QUEUE': 'account-deletion',
            'ACCOUNT_DELETION_HANDLER_URL': 'https://backend-sync.example.com/v1/users/account-deletion-wipes/run',
        }

        with patch.dict(os.environ, complete_prod_env, clear=True):
            with patch.object(cloud_tasks, 'assert_account_deletion_queue_exists'):
                cloud_tasks.validate_account_deletion_dispatch_configuration()

        with patch.dict(os.environ, {**complete_prod_env, 'ACCOUNT_DELETION_DISPATCH_MODE': 'inline'}, clear=True):
            with pytest.raises(RuntimeError, match='ACCOUNT_DELETION_DISPATCH_MODE=cloud_tasks'):
                cloud_tasks.validate_account_deletion_dispatch_configuration()

        incomplete = dict(complete_prod_env)
        incomplete.pop('ACCOUNT_DELETION_HANDLER_URL')
        with patch.dict(os.environ, incomplete, clear=True):
            with pytest.raises(RuntimeError, match='ACCOUNT_DELETION_HANDLER_URL'):
                cloud_tasks.validate_account_deletion_dispatch_configuration()

        with patch.dict(os.environ, {'OMI_ENV_STAGE': 'dev', 'ACCOUNT_DELETION_DISPATCH_MODE': 'inline'}, clear=True):
            cloud_tasks.validate_account_deletion_dispatch_configuration()


# ---------------------------------------------------------------------------
# Structural contract of routers/sync.py and main.py wiring
# ---------------------------------------------------------------------------


class TestSyncRouterStructure:
    @staticmethod
    def _read(relative_path):
        with open(os.path.join(BACKEND_DIR, relative_path), encoding='utf-8') as f:
            return f.read()

    def test_handler_endpoint_exists_with_oidc(self):
        source = self._read(os.path.join('routers', 'sync.py'))
        assert '"/v2/sync-jobs/run"' in source
        assert 'Depends(verify_cloud_tasks_oidc)' in source

    def test_startup_applies_the_account_deletion_dispatch_guard(self):
        source = self._read('main.py')
        assert 'validate_account_deletion_dispatch_configuration()' in source

    async def test_timeout_override_wired(self, monkeypatch):
        from starlette.applications import Starlette
        from starlette.requests import Request
        from starlette.responses import PlainTextResponse
        from config.request_timeouts import sync_jobs_path_timeouts
        from utils.other.timeout import TimeoutMiddleware

        paths = ('/v2/sync-jobs/run', '/v2/batch-census/run')

        async def route_statuses(path_timeouts, *, blocked):
            statuses = []

            async def handler(_request):
                if blocked:
                    await asyncio.Event().wait()
                return PlainTextResponse('ok')

            for path in paths:
                middleware = TimeoutMiddleware(Starlette(), paths_timeout=path_timeouts)
                request = Request(
                    {
                        'type': 'http',
                        'method': 'POST',
                        'path': path,
                        'headers': [],
                        'scheme': 'http',
                        'server': ('testserver', 80),
                        'client': ('testclient', 50000),
                        'query_string': b'',
                    }
                )
                response = await middleware.dispatch(request, handler)
                statuses.append(response.status_code)
            return statuses

        monkeypatch.delenv('HTTP_SYNC_JOBS_RUN_TIMEOUT', raising=False)
        default_timeouts = sync_jobs_path_timeouts()
        assert default_timeouts == {path: 1_500 for path in paths}
        assert await route_statuses(default_timeouts, blocked=False) == [200, 200]

        monkeypatch.setenv('HTTP_SYNC_JOBS_RUN_TIMEOUT', '0.5')
        configured_timeouts = sync_jobs_path_timeouts()
        assert configured_timeouts == {path: '0.5' for path in paths}
        assert await route_statuses(configured_timeouts, blocked=True) == [504, 504]

    def test_account_deletion_handler_exists_with_oidc(self):
        source = self._read(os.path.join('routers', 'users.py'))
        assert "'/v1/users/account-deletion-wipes/run'" in source
        handler = source[source.index('async def run_account_deletion_wipe') :]
        assert 'Depends(verify_account_deletion_cloud_tasks_oidc)' in handler[:250]
        assert 'try_acquire_job_run_lock' in handler
        assert 'claim_deletion_wipe_for_task' in handler
        assert 'status_code=500' in handler

    def test_v1_endpoint_unchanged(self):
        source = self._read(os.path.join('routers', 'sync.py'))
        assert '"/v1/sync-local-files"' in source


# ---------------------------------------------------------------------------
# Behavioral: post-enqueue cleanup must not unstage staged blobs
# ---------------------------------------------------------------------------


def _load_sync_router_for_fast_path():
    """Load routers/sync.py with heavy deps stubbed for fast-path behavioral tests."""
    from database import conversation_disclosure, listen_audio_writers  # noqa: F401 - load before flat database stubs
    from services import summary_debt_repair  # noqa: F401
    import contextvars
    import importlib.util
    from io import BytesIO
    from fastapi.routing import APIRoute
    from models.geolocation import geolocation_from_private_header as actual_geolocation_from_private_header
    from pydantic import BaseModel
    from database.sync_jobs import SyncLedgerFenceMode
    from database.legal_holds import DestructiveOperationInProgress as actual_destructive_operation_in_progress
    from utils.stt import outcomes as actual_outcomes
    from utils.stt import prerecorded_health as actual_prerecorded_health
    from utils.stt import speaker_match as actual_speaker_match
    from utils.stt import speaker_identity as actual_speaker_identity
    from utils.stt import transcript_admission as actual_transcript_admission
    from utils.stt import vendor_guard as actual_vendor_guard
    from utils import manual_speaker_assignments as actual_manual_assignments
    from utils.sync import lanes as actual_sync_lanes, rate_limit as actual_rl
    from utils import capture_evidence as actual_capture_evidence

    saved_modules = {}
    prior_utils_sync = sys.modules.get('utils.sync')
    mock_sync_jobs = MagicMock()

    heavy_deps = [
        'redis',
        'database',
        'database.redis_db',
        'database._client',
        'database.auth',
        'database.conversations',
        'database.users',
        'database.user_usage',
        'database.sync_ledger',
        'database.legal_holds',
        'database.sync_empty_recovery',
        'database.firestore_read_metrics',
        'firebase_admin',
        'google',
        'google.cloud',
        'google.cloud.firestore_v2',
        'opuslib',
        'pydub',
        'models',
        'models.conversation',
        'models.conversation_enums',
        'models.sync_contract',
        'models.geolocation',
        'models.sync_audio',
        'models.transcript_segment',
        'utils',
        'utils.account_cutover',
        'utils.account_cutover.access',
        'utils.analytics',
        'utils.byok',
        'utils.client_device',
        'utils.cloud_tasks',
        'utils.conversations',
        'utils.conversations.process_conversation',
        'utils.sync.bridge',
        'utils.conversations.factory',
        'utils.conversations.location',
        'utils.other',
        'utils.other.endpoints',
        'utils.other.storage',
        'utils.encryption',
        'utils.stt',
        'utils.stt.pre_recorded',
        'utils.stt.vad',
        'utils.fair_use',
        'utils.subscription',
        'utils.observability',
        'utils.observability.fallback',
        'utils.metrics',
        'utils.product_metrics',
        'utils.journey_metrics_contract',
        'utils.sync.rate_limit',
        'utils.sync.lanes',
        'utils.sync.provenance',
        'utils.sync.capture_manifest',
        'utils.log_sanitizer',
        'utils.http_client',
        'utils.multipart',
        'utils.request_validation',
        'utils.sync.files',
        'utils.sync.playback',
        'utils.sync.backfill',
        'utils.sync.content_id',
        'utils.speaker_assignment',
        'utils.speaker_permissions',
        'utils.speaker_identification',
        'utils.speaker_learning_jobs',
        'utils.stt.speaker_embedding',
        'utils.stt.owner_profile',
        'python_multipart',
        'python_multipart.multipart',
    ]

    for mod_name in heavy_deps:
        saved_modules[mod_name] = sys.modules.get(mod_name)
        sys.modules[mod_name] = MagicMock()

    sys.modules['database.legal_holds'].DestructiveOperationInProgress = actual_destructive_operation_in_progress
    sys.modules['utils.sync.capture_manifest'].RECOVERY_HEADER = 'X-Omi-Wal-Coverage-Recovery'

    # utils.conversations is a namespace package on disk (no __init__.py), so the
    # sync pipeline's submodule imports resolve only through a real __path__.
    # Replace the heavy_deps MagicMock parent with a real-path package and keep
    # the existing submodule stubs on top of it — otherwise a new module-level
    # import like utils.conversations.deterministic_minimum fails with
    # "'utils.conversations' is not a package" during the file-path re-exec below.
    conv_pkg = types.ModuleType('utils.conversations')
    conv_pkg.__path__ = [os.path.join(BACKEND_DIR, 'utils', 'conversations')]
    saved_modules['utils.conversations'] = sys.modules.get('utils.conversations')
    sys.modules['utils.conversations'] = conv_pkg
    sys.modules['utils.conversations.deterministic_minimum'] = MagicMock()

    sys.modules['utils'].__path__ = []
    # The upload-time unlimited_v2 backfill day cap defaults off; a bare MagicMock
    # attribute would read as enabled and defer every historical upload.
    sys.modules['utils'].backfill_hours_cap = types.SimpleNamespace(
        cap_enabled=lambda: False, defers_upload=lambda *_a, **_k: False
    )
    # These tests exercise Cloud Tasks dispatch, not voiceprint acquisition.
    # Register the new shared dependency under the existing non-package stubs.
    sys.modules['utils.stt.owner_profile'].load_owner_embedding = MagicMock(return_value=None)
    sys.modules['utils.stt.owner_profile'].validated_embedding = MagicMock(return_value=None)
    # Register pipeline submodules explicitly: MagicMock parents cannot resolve them.
    sys.modules['utils.conversations.location'].async_resolve_geolocation = _passthrough_async_resolve_geolocation
    sys.modules['utils.account_cutover.access'].should_skip_background_account_mutation = MagicMock(return_value=False)
    sys.modules['utils.multipart'].MultipartMaxPartSizeRoute = APIRoute
    sys.modules['utils.multipart'].SYNC_AUDIO_MAX_PART_SIZE = 200 * 1024 * 1024
    sys.modules['utils.multipart'].max_part_size = lambda _size: lambda endpoint: endpoint
    sys.modules['python_multipart'].__version__ = '0.0.99'
    sys.modules['python_multipart.multipart'].parse_options_header = MagicMock(return_value={})

    def _submit_with_context(executor, fn, *args, **kwargs):
        ctx = contextvars.copy_context()
        return executor.submit(ctx.run, fn, *args, **kwargs)

    async def _passthrough_run_blocking(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    mock_executors = MagicMock()
    mock_executors.critical_executor = MagicMock()
    mock_executors.sync_executor = MagicMock()
    mock_executors.postprocess_executor = MagicMock()
    mock_executors.storage_executor = MagicMock()
    mock_executors.submit_with_context = _submit_with_context
    # Imported helpers also await this API. Installing the async contract before
    # router import keeps their executor seam identical to the router's seam.
    mock_executors.run_blocking = _passthrough_run_blocking
    saved_modules['utils.executors'] = sys.modules.get('utils.executors')
    sys.modules['utils.executors'] = mock_executors

    sys.modules['database.redis_db'] = MagicMock(r=MagicMock())
    saved_modules['database.sync_jobs'] = sys.modules.get('database.sync_jobs')
    mock_sync_jobs.create_sync_job = MagicMock(
        return_value={
            'job_id': 'job-1',
            'uid': 'test-uid',
            'status': 'queued',
            'total_files': 1,
            'total_segments': 0,
        }
    )
    mock_sync_jobs.SyncLedgerFenceMode = SyncLedgerFenceMode
    mock_sync_jobs.get_sync_ledger_fence_mode = MagicMock(return_value=SyncLedgerFenceMode.LEGACY)
    mock_sync_jobs.sync_job_uses_ledger_fence = MagicMock(
        side_effect=lambda job: bool(job and job.get('ledger_fence_mode') == SyncLedgerFenceMode.ACTIVE.value)
    )
    mock_sync_jobs.mark_job_queued_for_retry = MagicMock()
    mock_sync_jobs.try_acquire_job_run_lock = MagicMock(return_value='legacy-lock-token')
    mock_sync_jobs.RUN_LOCK_TTL_SECONDS = 1800
    mock_sync_jobs.STALE_THRESHOLD_SECONDS = 600
    mock_sync_jobs.QUEUED_DISPATCH_STALE_SECONDS = 1800
    sys.modules['database.sync_jobs'] = mock_sync_jobs

    sys.modules['utils.fair_use'].is_hard_restricted = MagicMock(return_value=False)
    sys.modules['utils.fair_use'].get_hard_restriction_status = MagicMock(return_value=(False, None))
    sys.modules['utils.fair_use'].is_daily_audio_ceiling_exceeded = MagicMock(return_value=False)
    sys.modules['utils.fair_use'].is_dg_budget_exhausted = MagicMock(return_value=False)
    sys.modules['utils.fair_use'].get_enforcement_stage = MagicMock(return_value='off')
    sys.modules['utils.fair_use'].FAIR_USE_ENABLED = False
    sys.modules['utils.fair_use'].FAIR_USE_RESTRICT_DAILY_DG_MS = 0
    sys.modules['utils.subscription'].resolve_transcription_allowance = MagicMock(
        return_value=types.SimpleNamespace(managed=True, reason='plan_within_allowance')
    )
    subscription_stub = sys.modules['utils.subscription']

    def has_transcription_credits(uid, source=None):
        return subscription_stub.resolve_transcription_allowance(uid, source).managed

    subscription_stub.has_transcription_credits = MagicMock(side_effect=has_transcription_credits)
    sys.modules['utils.subscription'].TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS = frozenset(
        {'allowance_unavailable', 'usage_invalid'}
    )
    sys.modules['utils.request_validation'].parse_sync_filename_timestamp = MagicMock(return_value=time.time())
    sys.modules['utils.sync.files'].get_timestamp_from_path = MagicMock(return_value=time.time())
    saved_modules['utils.sync'] = prior_utils_sync
    sync_pkg = types.ModuleType('utils.sync')
    sync_pkg.__path__ = [os.path.join(BACKEND_DIR, 'utils', 'sync')]
    sys.modules['utils.sync'] = sync_pkg
    sys.modules['utils.sync'].files = sys.modules['utils.sync.files']
    sys.modules['utils.sync.rate_limit'].retry_after_until_next_utc_day = actual_rl.retry_after_until_next_utc_day
    sys.modules['utils.sync'].playback = sys.modules['utils.sync.playback']
    sys.modules['utils.sync.playback'].build_playback_artifact = MagicMock(return_value=b'')
    sys.modules['utils.sync.playback'].PlaybackBuildError = type('PlaybackBuildError', (Exception,), {})
    sys.modules['utils.cloud_tasks'].is_cloud_tasks_dispatch_enabled = MagicMock(return_value=True)
    sys.modules['utils.cloud_tasks'].enqueue_sync_job = MagicMock()
    # The handler-budget resolver bounds the budget by the real dispatch
    # deadline; a MagicMock attr would silently lose comparisons inside min().
    sys.modules['utils.cloud_tasks'].DISPATCH_DEADLINE_SECONDS = 1500
    sys.modules['utils.byok'].has_byok_keys = MagicMock(return_value=False)
    sys.modules['utils.client_device'].resolve_client_device = MagicMock(
        return_value=types.SimpleNamespace(
            client_device_id='ios_a1b2c3d4',
            device_hash='a1b2c3d4',
            platform='ios',
            app_version=None,
        )
    )
    sys.modules['utils.client_device'].resolve_client_device_from_request = MagicMock(
        return_value=types.SimpleNamespace(client_device_id=None, platform=None)
    )
    sys.modules['database.sync_ledger'].claim_sync_content = MagicMock(return_value={'outcome': 'owned'})
    sys.modules['database.sync_ledger'].release_sync_content_claim = MagicMock()
    sys.modules['database.sync_ledger'].release_sync_content_claim_after_job_retired = MagicMock()
    sys.modules['database.sync_ledger'].mark_sync_content_completed = MagicMock()
    sys.modules['database.sync_ledger'].try_mark_sync_content_side_effect = MagicMock(return_value=True)
    sys.modules['utils.sync.backfill'].release_backfill_slot = MagicMock()
    sys.modules['utils.sync.backfill'].reserve_backfill_speech = MagicMock(
        return_value=MagicMock(allowed=True, reason=None, retry_after=None)
    )
    sys.modules['utils.sync.content_id'].compute_sync_content_id = MagicMock(return_value='content-1')
    sys.modules['utils.sync.capture_manifest'].verify_capture_manifest = MagicMock(
        return_value=[{'name': 'test.opus', 'sha256': '0' * 64}]
    )
    sys.modules['utils.sync.capture_manifest'].manifest_claims_match_paths = MagicMock(return_value=True)
    sys.modules['utils.sync.capture_manifest'].issue_capture_manifest = MagicMock(return_value='manifest')

    sync_dispatch_fallback_calls = []
    sync_dispatch_attempt_modes = []

    def _track_record_fallback(**kwargs):
        sync_dispatch_fallback_calls.append(kwargs)

    def _counter_labels(**kwargs):
        child = MagicMock()
        mode = kwargs.get('mode')

        def _inc():
            sync_dispatch_attempt_modes.append(mode)

        child.inc = _inc
        return child

    mock_counter = MagicMock()
    mock_counter.labels = _counter_labels
    # Re-assign after the MagicMock loop so submodule imports resolve as a package.
    obs_pkg = types.ModuleType('utils.observability')
    obs_pkg.__path__ = []  # type: ignore[attr-defined]
    fallback_mod = types.ModuleType('utils.observability.fallback')
    fallback_mod.record_fallback = _track_record_fallback
    transcription_mod = types.ModuleType('utils.observability.transcription')
    transcription_mod.record_sync_transcription_outcome = MagicMock()
    transcription_mod.record_sync_intake_outcome = MagicMock()
    journeys_mod = types.ModuleType('utils.observability.journeys')
    journeys_mod.record_client_journey_accepted = MagicMock()
    journeys_mod.record_client_journey_terminal = MagicMock()
    journeys_mod.record_journey_accepted = MagicMock()
    shape_mod = types.ModuleType('utils.conversation_shape')
    shape_mod.observe_completed_conversation_shape = MagicMock()
    saved_modules['utils.conversation_shape'] = sys.modules.get('utils.conversation_shape')
    saved_modules['utils.stt.outcomes'] = sys.modules.get('utils.stt.outcomes')
    saved_modules['utils.stt.speaker_match'] = sys.modules.get('utils.stt.speaker_match')
    saved_modules['utils.stt.speaker_identity'] = sys.modules.get('utils.stt.speaker_identity')
    saved_modules['utils.stt.transcript_admission'] = sys.modules.get('utils.stt.transcript_admission')
    saved_modules['utils.manual_speaker_assignments'] = sys.modules.get('utils.manual_speaker_assignments')
    sys.modules['utils.observability'] = obs_pkg
    # Empty __path__ hides new observability modules. Derive the rest from disk
    # so held_content (and the next sibling) resolve; spies above stay in place.
    from testing.import_isolation import install_package_submodule_stubs

    install_package_submodule_stubs(
        'utils.observability',
        saved_modules,
        overrides={
            'utils.observability.fallback': fallback_mod,
            'utils.observability.transcription': transcription_mod,
            'utils.observability.journeys': journeys_mod,
        },
    )
    sys.modules['utils.conversation_shape'] = shape_mod
    sys.modules['utils.stt.outcomes'] = actual_outcomes
    # Keep the empty-success guard's vendor-state reads real (stdlib+prometheus
    # only): the guard resolves them lazily at call time, and a MagicMock
    # parent for utils.stt is not a package.
    saved_modules['utils.stt.prerecorded_health'] = sys.modules.get('utils.stt.prerecorded_health')
    saved_modules['utils.stt.vendor_guard'] = sys.modules.get('utils.stt.vendor_guard')
    sys.modules['utils.stt.prerecorded_health'] = actual_prerecorded_health
    sys.modules['utils.stt.vendor_guard'] = actual_vendor_guard
    # Keep the decision policy real (pure, dependency-free): the sync pipeline now
    # calls select_speaker_match(), and a MagicMock stand-in would return a MagicMock
    # decision whose fields blow up the %.3f log formatting even on an empty match set.
    sys.modules['utils.stt.speaker_match'] = actual_speaker_match
    # Keep allocator + receipt policy real: assignment.py imports both at module
    # scope, and MagicMock parents for utils / utils.stt are not packages.
    sys.modules['utils.stt.speaker_identity'] = actual_speaker_identity
    sys.modules['utils.stt.transcript_admission'] = actual_transcript_admission
    sys.modules['utils.manual_speaker_assignments'] = actual_manual_assignments
    # Keep the S1 evidence envelope builder real (pure, stdlib-only): the sync
    # pipeline imports unknown_envelope at module scope, and a MagicMock parent
    # for utils is not a package.
    saved_modules['utils.capture_evidence'] = sys.modules.get('utils.capture_evidence')
    sys.modules['utils.capture_evidence'] = actual_capture_evidence
    saved_modules['utils.sync.lanes'] = sys.modules.get('utils.sync.lanes')
    # Keep SyncLane real: the dispatch job payload JSON-serializes lane as a str-enum
    # value, and a MagicMock lane breaks json.dumps. lanes.py is stdlib-only.
    sys.modules['utils.sync.lanes'] = actual_sync_lanes
    sys.modules['utils.metrics'] = MagicMock(OMI_SYNC_DISPATCH_ATTEMPTS_TOTAL=mock_counter)

    class _AudioPrecacheResponse(BaseModel):
        pass

    class _AudioUrlsResponse(BaseModel):
        pass

    sys.modules['models.sync_audio'].AudioPrecacheResponse = _AudioPrecacheResponse
    sys.modules['models.sync_audio'].AudioUrlsResponse = _AudioUrlsResponse
    sys.modules['models.geolocation'].geolocation_from_private_header = actual_geolocation_from_private_header

    sys.modules.pop('routers.sync', None)
    sys.modules.pop('utils.sync.legacy_segment_core', None)
    sys.modules.pop('utils.sync.ledger_completion', None)
    spec = importlib.util.spec_from_file_location(
        'sync_post_enqueue_cleanup',
        os.path.join(BACKEND_DIR, 'routers', 'sync.py'),
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.upload_entitlement = SimpleNamespace(classify=lambda _uid: 'unknown')
    module.early_session_conflict = SimpleNamespace(refusal=AsyncMock(return_value=None))  # Full route.

    module.run_blocking = _passthrough_run_blocking
    module._retrieve_file_paths_v2 = MagicMock(return_value=['syncing/test-uid/job-1/file.bin'])
    # This route harness uses synthetic paths without source bytes or metadata.
    # Real retained-anchor classification is covered by recovery admission tests.
    module.retained_source_offsets = MagicMock(return_value={})
    module._capture_matches_server_conversation = MagicMock(return_value=True)
    module._stage_files_to_gcs = MagicMock()
    module._cleanup_files = MagicMock()
    module._finalize_sync_job_failure = AsyncMock()

    return module, saved_modules, mock_sync_jobs, BytesIO, sync_dispatch_fallback_calls, sync_dispatch_attempt_modes


def _enable_active_ledger_fence(module):
    """Make a fast-path router fixture classify persisted active jobs literally.

    The router module is deliberately loaded with a synthetic dependency graph.
    Other tests can replace that graph, so these behavioral cases must not rely
    on a default ``MagicMock`` truth value for the persisted rollout marker.
    """
    module.sync_job_uses_ledger_fence = MagicMock(
        side_effect=lambda job: bool(job and job.get('ledger_fence_mode') == 'active')
    )


def test_polling_stale_job_releases_retry_claim_through_owned_finalizer():
    """A stale poll owns the lease before it publishes a retryable failure."""
    module, saved_modules, _, _, _, _ = _load_sync_router_for_fast_path()
    stale_job = {
        'job_id': 'job-1',
        'uid': 'test-uid',
        'status': 'processing',
        'content_id': 'content-1',
        'stt_provider': 'deepgram',
        'stt_model': 'nova-3',
        'lane': 'fresh',
        'dispatch_mode': 'cloud_tasks',
        'ledger_fence_mode': 'active',
    }
    failed_job = {**stale_job, 'status': 'failed', 'reason_code': 'sync_worker_stale'}
    try:
        module.get_sync_ledger_fence_mode = MagicMock(return_value=module.SyncLedgerFenceMode.ACTIVE)
        _enable_active_ledger_fence(module)
        module.get_sync_job = MagicMock(side_effect=[stale_job, stale_job])
        module.is_sync_job_stale = MagicMock(return_value=True)
        module.try_acquire_sync_job_run_lock = MagicMock(return_value='1:poll-lock')
        module.release_job_run_lock = MagicMock()
        module.bind_or_converge_sync_ledger_completion = MagicMock(return_value=None)
        module.delete_sync_job_run_lock_epoch = MagicMock()
        module.finalize_sync_job_failure_now = MagicMock(return_value=failed_job)

        response = module.get_sync_job_status('job-1', uid='test-uid')

        assert response['status'] == 'failed'
        assert response['reason_code'] == 'sync_worker_stale'
        module.finalize_sync_job_failure_now.assert_called_once_with(
            job_id='job-1',
            uid='test-uid',
            content_id='content-1',
            error_code='sync_worker_stale',
            outcome=module.TranscriptionOutcome.UPSTREAM_ERROR,
            provider='deepgram',
            model='nova-3',
            lane='fresh',
            run_lock_token='1:poll-lock',
        )
        module.bind_or_converge_sync_ledger_completion.assert_called_once_with(
            job_id='job-1',
            uid='test-uid',
            content_id='content-1',
            run_lock_token='1:poll-lock',
        )
        module.release_job_run_lock.assert_called_once_with('job-1', '1:poll-lock')
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for mod_name, original in saved_modules.items():
            if original is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = original


def test_polling_never_dispatched_queued_job_finalizes_as_dispatch_lost():
    """#10033: a queued cloud_tasks job whose task was lost finalizes with the
    dispatch-lost code so it is separable from died-worker staleness."""
    module, saved_modules, _, _, _, _ = _load_sync_router_for_fast_path()
    stale_job = {
        'job_id': 'job-q',
        'uid': 'test-uid',
        'status': 'queued',
        'content_id': 'content-q',
        'stt_provider': 'deepgram',
        'stt_model': 'nova-3',
        'lane': 'fresh',
        'dispatch_mode': 'cloud_tasks',
        'ledger_fence_mode': 'active',
        'started_at': None,
    }
    failed_job = {**stale_job, 'status': 'failed', 'reason_code': 'sync_dispatch_lost'}
    try:
        module.get_sync_ledger_fence_mode = MagicMock(return_value=module.SyncLedgerFenceMode.ACTIVE)
        _enable_active_ledger_fence(module)
        module.get_sync_job = MagicMock(side_effect=[stale_job, stale_job])
        module.is_sync_job_stale = MagicMock(return_value=True)
        module.try_acquire_sync_job_run_lock = MagicMock(return_value='1:poll-lock')
        module.release_job_run_lock = MagicMock()
        module.bind_or_converge_sync_ledger_completion = MagicMock(return_value=None)
        module.delete_sync_job_run_lock_epoch = MagicMock()
        module.finalize_sync_job_failure_now = MagicMock(return_value=failed_job)

        response = module.get_sync_job_status('job-q', uid='test-uid')

        assert response['status'] == 'failed'
        assert response['reason_code'] == 'sync_dispatch_lost'
        assert module.finalize_sync_job_failure_now.call_args.kwargs['error_code'] == 'sync_dispatch_lost'
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for mod_name, original in saved_modules.items():
            if original is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = original


def test_polling_stale_job_lease_loss_preserves_newer_owner_retry_material():
    """A stale poll that loses ledger fencing cannot publish or release a newer owner's work."""
    module, saved_modules, _, _, _, _ = _load_sync_router_for_fast_path()
    stale_job = {
        'job_id': 'job-1',
        'uid': 'test-uid',
        'status': 'processing',
        'content_id': 'content-1',
        'stt_provider': 'deepgram',
        'stt_model': 'nova-3',
        'lane': 'backfill',
        'dispatch_mode': 'cloud_tasks',
        'ledger_fence_mode': 'active',
    }
    try:
        module.get_sync_ledger_fence_mode = MagicMock(return_value=module.SyncLedgerFenceMode.ACTIVE)
        _enable_active_ledger_fence(module)
        module.get_sync_job = MagicMock(side_effect=[stale_job, stale_job])
        module.is_sync_job_stale = MagicMock(return_value=True)
        module.try_acquire_sync_job_run_lock = MagicMock(return_value='2:poll-lock')
        module.release_job_run_lock = MagicMock()
        module.bind_or_converge_sync_ledger_completion = MagicMock(
            side_effect=module.SyncJobRunLeaseLost('newer ledger epoch owns retry material')
        )
        module.finalize_sync_job_failure_now = MagicMock()
        module.release_backfill_slot = MagicMock()
        module.release_sync_content_claim = MagicMock()
        module.release_sync_content_claim_after_job_retired = MagicMock()

        response = module.get_sync_job_status('job-1', uid='test-uid')

        assert response['status'] == 'processing'
        module.bind_or_converge_sync_ledger_completion.assert_called_once_with(
            job_id='job-1',
            uid='test-uid',
            content_id='content-1',
            run_lock_token='2:poll-lock',
        )
        module.finalize_sync_job_failure_now.assert_not_called()
        module.release_backfill_slot.assert_not_called()
        module.release_sync_content_claim.assert_not_called()
        module.release_sync_content_claim_after_job_retired.assert_not_called()
        module.release_job_run_lock.assert_called_once_with('job-1', '2:poll-lock')
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for mod_name, original in saved_modules.items():
            if original is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = original


def test_polling_never_finalizes_stale_job_while_an_active_run_owns_lease():
    """The status read remains processing when another worker holds the lease."""
    module, saved_modules, _, _, _, _ = _load_sync_router_for_fast_path()
    stale_job = {
        'job_id': 'job-1',
        'uid': 'test-uid',
        'status': 'processing',
        'lane': 'fresh',
        'dispatch_mode': 'cloud_tasks',
        'ledger_fence_mode': 'active',
    }
    try:
        module.get_sync_ledger_fence_mode = MagicMock(return_value=module.SyncLedgerFenceMode.ACTIVE)
        _enable_active_ledger_fence(module)
        module.get_sync_job = MagicMock(return_value=stale_job)
        module.is_sync_job_stale = MagicMock(return_value=True)
        module.try_acquire_sync_job_run_lock = MagicMock(return_value=None)
        module.finalize_sync_job_failure_now = MagicMock()

        response = module.get_sync_job_status('job-1', uid='test-uid')

        assert response['status'] == 'processing'
        module.finalize_sync_job_failure_now.assert_not_called()
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for mod_name, original in saved_modules.items():
            if original is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = original


def test_polling_never_finalizes_a_stale_inline_job():
    """An inline coordinator can outlive cancellation, so it is its own terminal owner."""
    module, saved_modules, _, _, _, _ = _load_sync_router_for_fast_path()
    stale_job = {
        'job_id': 'job-1',
        'uid': 'test-uid',
        'status': 'processing',
        'lane': 'fresh',
        'dispatch_mode': 'inline',
    }
    try:
        module.get_sync_job = MagicMock(return_value=stale_job)
        module.is_sync_job_stale = MagicMock(return_value=True)
        module.try_acquire_sync_job_run_lock = MagicMock(return_value='unexpected-lock')
        module.finalize_sync_job_failure_now = MagicMock()

        response = module.get_sync_job_status('job-1', uid='test-uid')

        assert response['status'] == 'processing'
        module.try_acquire_sync_job_run_lock.assert_not_called()
        module.finalize_sync_job_failure_now.assert_not_called()
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for mod_name, original in saved_modules.items():
            if original is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = original


def test_polling_active_terminal_retries_claim_cleanup_before_exposing_result():
    """An inline terminal remains retryable to the WAL until its exact claim is released."""
    module, saved_modules, _, _, _, _ = _load_sync_router_for_fast_path()
    terminal_job = {
        'job_id': 'job-1',
        'uid': 'test-uid',
        'status': 'partial_failure',
        'content_id': 'content-1',
        'lane': 'fresh',
        'dispatch_mode': 'inline',
        'ledger_fence_mode': 'active',
        'failed_segments': 1,
        'total_segments': 1,
    }
    cleanup_order = []

    def _release_retired_claim(uid, content_id, job_id):
        cleanup_order.append(('release', uid, content_id, job_id))
        if len(cleanup_order) == 1:
            raise ConnectionError('ledger temporarily unavailable')

    try:
        module.get_sync_ledger_fence_mode = MagicMock(return_value=module.SyncLedgerFenceMode.ACTIVE)
        _enable_active_ledger_fence(module)
        module.get_sync_job = MagicMock(return_value=terminal_job)
        module.is_sync_job_stale = MagicMock(return_value=False)
        module.release_sync_content_claim_after_job_retired = MagicMock(side_effect=_release_retired_claim)
        module.delete_sync_job_run_lock_epoch = MagicMock(
            side_effect=lambda job_id: cleanup_order.append(('epoch', job_id))
        )

        with pytest.raises(module.HTTPException) as first_poll:
            module.get_sync_job_status('job-1', uid='test-uid')

        assert first_poll.value.status_code == 503
        assert first_poll.value.headers == {'Retry-After': '10'}
        assert cleanup_order == [('release', 'test-uid', 'content-1', 'job-1')]
        module.delete_sync_job_run_lock_epoch.assert_not_called()

        response = module.get_sync_job_status('job-1', uid='test-uid')

        assert response['status'] == 'partial_failure'
        assert response['failed_segments'] == 1
        assert cleanup_order == [
            ('release', 'test-uid', 'content-1', 'job-1'),
            ('release', 'test-uid', 'content-1', 'job-1'),
            ('epoch', 'job-1'),
        ]
        module.release_sync_content_claim_after_job_retired.assert_has_calls(
            [
                unittest.mock.call('test-uid', 'content-1', 'job-1'),
                unittest.mock.call('test-uid', 'content-1', 'job-1'),
            ]
        )
        module.delete_sync_job_run_lock_epoch.assert_called_once_with('job-1')
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for mod_name, original in saved_modules.items():
            if original is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = original


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['batch_final_pass', 'sync_reprocess'])
async def test_standby_batch_task_is_not_consumed(kind):
    """The hard-cutover standby mode leaves queued batch work untouched for later delivery."""
    module, saved_modules, _, _, _, _ = _load_sync_router_for_fast_path()
    request = MagicMock()
    request.json = AsyncMock(return_value={'kind': kind, 'uid': 'test-uid'})
    try:
        module.get_sync_ledger_fence_mode = MagicMock(return_value=module.SyncLedgerFenceMode.STANDBY)
        module.warm_rollout_cohorts = AsyncMock()
        module.enrichment_response = AsyncMock()

        response = await module.run_sync_job(request, task_retry_count=0)

        assert response.status_code == 503
        assert json.loads(response.body) == {'status': 'cutover_standby'}
        module.warm_rollout_cohorts.assert_not_awaited()
        module.enrichment_response.assert_not_awaited()
    finally:
        _restore_sync_modules(saved_modules)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'payload',
    [
        {'uid': 'test-uid', 'job_id': 'job-1', 'lane': 'backfill'},
        {'uid': 'test-uid', 'job_id': 'job-1', 'sequencer_epoch': 3},
        {'kind': 'unknown'},
        None,
    ],
)
async def test_legacy_sync_task_is_dropped_without_a_fence_read_or_retry(payload, monkeypatch):
    """Legacy sync transcription is deleted (plan C C11): a stale legacy delivery is
    consumed with a 200, never retried, and counted as a legacy-dark ack."""
    module, saved_modules, _, _, _, _ = _load_sync_router_for_fast_path()
    request = MagicMock()
    request.json = AsyncMock(return_value=payload)
    try:
        module.get_sync_ledger_fence_mode = MagicMock(side_effect=AssertionError('no fence read for a dropped task'))
        module.warm_rollout_cohorts = AsyncMock()
        module.enrichment_response = AsyncMock()
        ack = MagicMock()
        monkeypatch.setattr(module.legacy_dark, 'record_dark_ack', ack)

        response = await module.run_sync_job(request, task_retry_count=0)

        assert response.status_code == 200
        assert json.loads(response.body) == {'status': 'dropped', 'reason': 'legacy_retired'}
        ack.assert_called_once_with(module.legacy_dark.LegacyDarkReason.LEGACY_RETIRED)
        module.warm_rollout_cohorts.assert_not_awaited()
        module.enrichment_response.assert_not_awaited()
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for mod_name, orig in saved_modules.items():
            if orig is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = orig


@pytest.mark.asyncio
@pytest.mark.parametrize('single_resolve_percentage', [0, 100])
async def test_fresh_admission_daily_ceiling_prevents_staging_or_dispatch(monkeypatch, single_resolve_percentage):
    """A fresh V2 upload over the hard ceiling must leave its WAL audio untouched."""
    from starlette.datastructures import UploadFile

    module, saved_modules, mock_sync_jobs, BytesIO, _, _ = _load_sync_router_for_fast_path()
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', f'{{"sync_allowance_single_resolve": {single_resolve_percentage}}}')
    module.is_daily_audio_ceiling_exceeded = MagicMock(return_value=True)
    module._fair_use_restriction_response = AsyncMock(
        return_value=module.JSONResponse(status_code=429, content={'code': 'fair_use_restricted'})
    )
    module.start_background_task = MagicMock()
    module.classify_sync_lane = MagicMock(
        return_value=types.SimpleNamespace(
            lane=module.SyncLane.FRESH,
            trust=types.SimpleNamespace(value='device_bound'),
            reason='recent_capture',
            maximum_age_seconds=60,
            automatic_recovery_allowed=True,
        )
    )

    try:
        upload = UploadFile(filename='test.opus', file=BytesIO(b'\x00' * 10))
        response = await module.sync_local_files_v2(files=[upload], uid='test-uid')

        assert response.status_code == 429
        assert json.loads(response.body) == {'code': 'fair_use_restricted'}
        module.is_daily_audio_ceiling_exceeded.assert_called_once_with('test-uid')
        module._fair_use_restriction_response.assert_awaited_once()
        restriction_kwargs = module._fair_use_restriction_response.await_args.kwargs
        assert restriction_kwargs['uid'] == 'test-uid'
        assert restriction_kwargs['retry_after'] > 0
        module._retrieve_file_paths_v2.assert_not_called()
        mock_sync_jobs.create_sync_job.assert_not_called()
        module.claim_sync_content.assert_not_called()
        module.enqueue_sync_job.assert_not_called()
        module.start_background_task.assert_not_called()
        module.resolve_transcription_allowance.assert_not_called()
        module.has_transcription_credits.assert_not_called()
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for mod_name, orig in saved_modules.items():
            if orig is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = orig


def test_sync_task_budget_expiry_during_route_preamble_records_preamble_timeout_reason():
    """The preamble-deadline branches record reason='preamble_timeout'; the
    fallback vocabulary must contain it or bucket_reason silently exports it
    as 'other' and operators cannot distinguish route-setup expiry from
    unrelated fallback failures (backend/AGENTS.md fallback telemetry rule)."""

    from utils.observability.fallback import ALLOWED_REASONS, bucket_reason

    assert 'preamble_timeout' in ALLOWED_REASONS
    assert bucket_reason('preamble_timeout') == 'preamble_timeout'


@pytest.mark.asyncio
async def test_oversized_backfill_upload_is_rejected_before_staging_or_custody_transfer():
    from starlette.datastructures import UploadFile
    from utils.sync.input_limits import MAX_BACKFILL_FILES

    module, saved_modules, jobs, BytesIO, _, _ = _load_sync_router_for_fast_path()
    module.classify_sync_lane = MagicMock(
        return_value=types.SimpleNamespace(
            lane=module.SyncLane.BACKFILL,
            reason='synthetic',
            trust=module.CaptureTimeTrust.LEGACY,
            maximum_age_seconds=None,
        )
    )
    try:
        # Admission limits apply to audio payloads; empty clips now complete as no-ops.
        uploads = [
            UploadFile(filename='test.opus', file=BytesIO(b'\x01\x00\x00\x00\x42'))
            for _ in range(MAX_BACKFILL_FILES + 1)
        ]
        with pytest.raises(module.HTTPException) as error:
            await module.sync_local_files_v2(files=uploads, uid='test-uid')
        assert error.value.status_code == 413
        module._retrieve_file_paths_v2.assert_not_called()
        jobs.create_sync_job.assert_not_called()
        module.claim_sync_content.assert_not_called()
        module.enqueue_sync_job.assert_not_called()
        assert all(upload.file.tell() == 0 for upload in uploads)
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        for name, original in saved_modules.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original


def _decision(module, lane, reason='synthetic'):
    return types.SimpleNamespace(
        lane=lane,
        reason=reason,
        trust=module.CaptureTimeTrust.LEGACY,
        maximum_age_seconds=None,
        automatic_recovery_allowed=True,
    )


def _restore_modules(saved_modules):
    sys.modules.pop('routers.sync', None)
    sys.modules.pop('utils.sync.legacy_segment_core', None)
    for name, original in saved_modules.items():
        if original is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = original


@pytest.mark.asyncio
async def test_over_cap_upload_in_the_final_fresh_lane_is_not_rejected_by_the_backfill_cap():
    from starlette.datastructures import UploadFile
    from utils.sync.input_limits import MAX_BACKFILL_FILES

    module, saved_modules, _, BytesIO, _, _ = _load_sync_router_for_fast_path()
    module.classify_sync_lane = MagicMock(return_value=_decision(module, module.SyncLane.FRESH))
    module.validate_backfill_uploads = MagicMock()
    try:
        # Admission limits apply to audio payloads; empty clips now complete as no-ops.
        uploads = [
            UploadFile(filename='test.opus', file=BytesIO(b'\x01\x00\x00\x00\x42'))
            for _ in range(MAX_BACKFILL_FILES + 1)
        ]
        try:
            await module.sync_local_files_v2(files=uploads, uid='test-uid')
        except module.HTTPException as error:
            assert error.status_code != 413
        except Exception:
            pass  # Later fresh-lane stubs may stop the call; only the cap matters here.
        module.validate_backfill_uploads.assert_not_called()
    finally:
        _restore_modules(saved_modules)


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-v']))


@pytest.mark.asyncio
@pytest.mark.parametrize('batch_status', [202, 503])
async def test_batch_cohort_upload_never_dispatches_or_claims_legacy(monkeypatch, batch_status):
    """Even ambiguous batch admission owns the route; it must never fall through."""
    from starlette.datastructures import UploadFile
    from fastapi.responses import JSONResponse

    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    module, saved_modules, mock_sync_jobs, BytesIO, _, _ = _load_sync_router_for_fast_path()
    accepted = AsyncMock(return_value=JSONResponse(status_code=batch_status, content={'job_id': 'bp_synthetic'}))
    module.accept_batch_upload = accepted
    module.run_full_pipeline_background_async = AsyncMock()
    try:
        upload = UploadFile(filename='test.opus', file=BytesIO(b'synthetic-audio'))
        response = await module.sync_local_files_v2(files=[upload], uid='test-uid')
        assert response.status_code == batch_status
        accepted.assert_awaited_once()
        module.create_sync_job.assert_not_called()
        module.claim_sync_content.assert_not_called()
        module.enqueue_sync_job.assert_not_called()
        module.release_sync_content_claim.assert_not_called()
        module.run_full_pipeline_background_async.assert_not_called()
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for name, original in saved_modules.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original


@pytest.mark.asyncio
async def test_coalesced_enrichment_task_uses_adapter_before_legacy_job_parsing(monkeypatch):
    module, saved_modules, _, _, _, _ = _load_sync_router_for_fast_path()
    handler = AsyncMock(return_value=module.JSONResponse(status_code=200, content={'status': 'processed'}))
    module.enrichment_response = handler
    request = MagicMock()
    payload = {'kind': 'sync_reprocess', 'key': 'a' * 64, 'task_token': 'b' * 32}
    request.json = AsyncMock(return_value=payload)
    try:
        response = await module.run_sync_job(request, task_retry_count=0)
        assert response.status_code == 200
        handler.assert_awaited_once_with(payload)
        module.get_sync_job.assert_not_called()
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for name, original in saved_modules.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original


def test_deferred_processing_job_is_not_stale_until_its_replacement_is_due():
    """A budget-deferred job sits processing without a run lock between the
    preserved lock's expiry and its scheduled replacement; polling must not
    treat that planned silence as a lost owner, but must resume once the
    replacement is overdue so a lost replacement still self-heals."""

    sync_jobs, _ = _load_sync_jobs()
    job = {
        'status': 'processing',
        'dispatch_mode': 'cloud_tasks',
        'updated_at': 1_000.0,
        'deferred_until': 5_000.0,
    }
    silent_past_threshold = 1_000.0 + sync_jobs.STALE_THRESHOLD_SECONDS + 1

    assert sync_jobs.is_sync_job_stale(job, now=silent_past_threshold) is False
    assert sync_jobs.is_sync_job_stale(job, now=4_999.0) is False
    assert sync_jobs.is_sync_job_stale(job, now=5_000.0) is True
    assert sync_jobs.is_sync_job_stale({**job, 'deferred_until': 'later'}, now=silent_past_threshold) is True
    assert sync_jobs.is_sync_job_stale({**job, 'dispatch_mode': 'sequenced'}, now=6_000.0) is False
    # Overdue marker on a queued job is the recovery signal even when an
    # earlier retryable failure left attempt/started_at populated: the
    # budget-deferral chain already spent the queue's attempts, so no pending
    # queue retry exists to protect.
    assert (
        sync_jobs.is_sync_job_stale({**job, 'status': 'queued', 'attempt': 1, 'started_at': 900.0}, now=6_000.0) is True
    )


def test_deferred_queued_job_is_not_dispatch_lost_before_its_replacement_is_due():
    """A budget expiry during post-lock setup (staged download, account checks)
    leaves the job queued with the deferral marker set and no run lock held;
    the replacement is scheduled past the preserved lock's TTL (~31 minutes),
    beyond the 30-minute queued-dispatch-stale threshold. The marker must guard
    that window in the queued state too, then resume dispatch-lost detection
    once the replacement is overdue so a lost replacement still self-heals."""

    sync_jobs, _ = _load_sync_jobs()
    job = {
        'status': 'queued',
        'dispatch_mode': 'cloud_tasks',
        'started_at': None,
        'attempt': None,
        'updated_at': 1_000.0,
        'deferred_until': 5_000.0,
    }
    past_queued_threshold = 1_000.0 + sync_jobs.QUEUED_DISPATCH_STALE_SECONDS + 1

    assert sync_jobs.is_sync_job_stale(job, now=past_queued_threshold) is False
    assert sync_jobs.is_sync_job_stale(job, now=4_999.0) is False
    assert sync_jobs.is_sync_job_stale(job, now=5_000.0) is True
    # No marker: normal queued dispatch-lost detection is untouched.
    assert (
        sync_jobs.is_sync_job_stale({k: v for k, v in job.items() if k != 'deferred_until'}, now=past_queued_threshold)
        is True
    )
    # A marker that is not a number protects nothing.
    assert sync_jobs.is_sync_job_stale({**job, 'deferred_until': 'later'}, now=past_queued_threshold) is True


def test_processing_transition_retires_the_deferral_marker():
    """The delivery that transitions a job to processing IS the deferred
    replacement arriving: the marker must be retired by that transition rather
    than lingering to suppress stale detection for a job that is actively
    running under a fresh run lock. Both the fenced and legacy transitions
    clear it."""

    redis_client = fakeredis.FakeRedis()
    sync_jobs, _ = _load_sync_jobs(redis_client)
    job_id = 'job-1'
    deferred_until = time.time() + sync_jobs.QUEUED_DISPATCH_STALE_SECONDS
    _seed_fenced_job(
        redis_client,
        sync_jobs,
        job_id,
        {
            'job_id': job_id,
            'status': 'queued',
            'lane': 'backfill',
            'result': None,
            'deferred_until': deferred_until,
        },
        owner='owner-a',
    )

    processing = sync_jobs.fenced_mark_job_processing(job_id, 'owner-a', now=100.0)

    assert processing.applied is True
    assert processing.job['status'] == 'processing'
    assert processing.job['deferred_until'] is None

    # Legacy (tokenless) path: same retirement on its queued->processing CAS.
    legacy_job_id = 'job-legacy'
    redis_client.set(
        f'{sync_jobs.JOB_KEY_PREFIX}{legacy_job_id}',
        json.dumps(
            {
                'job_id': legacy_job_id,
                'status': 'queued',
                'lane': 'backfill',
                'result': None,
                'deferred_until': deferred_until,
            },
            separators=(',', ':'),
        ),
        ex=12_345,
    )
    legacy = sync_jobs.mark_job_processing(legacy_job_id)
    assert legacy is not None
    assert legacy['status'] == 'processing'
    assert legacy['deferred_until'] is None


@pytest.mark.asyncio
async def test_route_preamble_stall_in_fence_read_ends_request_at_the_route_deadline():
    """The production-fence read a batch task makes must be inside the route
    deadline too: a stalled read would hang the request before any work runs;
    the queue-owned 409 ends it inside the budget instead."""

    module, saved_modules, _, _, fallback_calls, _ = _load_sync_router_for_fast_path()
    request = MagicMock()
    request.json = AsyncMock(return_value={'kind': 'sync_reprocess', 'uid': 'test-uid'})
    module.warm_rollout_cohorts = AsyncMock()
    module.enrichment_response = AsyncMock()
    module.get_sync_ledger_fence_mode = MagicMock()  # stalled via run_blocking, never returns
    passthrough_run_blocking = module.run_blocking

    async def _fence_read_stalls(_executor, fn, *args, **kwargs):
        if fn is module.get_sync_ledger_fence_mode:
            await asyncio.sleep(30)
        return await passthrough_run_blocking(_executor, fn, *args, **kwargs)

    try:
        module.SYNC_JOB_HANDLER_BUDGET_SECONDS = 0.05
        module.run_blocking = _fence_read_stalls
        started = time.monotonic()

        response = await module.run_sync_job(request, task_retry_count=0)
        elapsed = time.monotonic() - started

        assert response.status_code == 409
        assert json.loads(response.body) == {'status': 'locked'}
        assert elapsed < 5
        module.warm_rollout_cohorts.assert_not_awaited()
        module.enrichment_response.assert_not_awaited()
        assert [call['reason'] for call in fallback_calls] == ['preamble_timeout']
    finally:
        sys.modules.pop('routers.sync', None)
        sys.modules.pop('utils.sync.legacy_segment_core', None)
        sys.modules.pop('utils.sync.ledger_completion', None)
        for name, original in saved_modules.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original


def _legacy_preamble_module(job_status, stalled_fn_name=None, raises=None):
    """Direct (epoch-less) backfill delivery with the sequencer on, stubbed so a
    single preamble await can stall or fail."""
    module, saved_modules, _, _, fallback_calls, _ = _load_sync_router_for_fast_path()
    request = MagicMock()
    request.json = AsyncMock(return_value={'uid': 'test-uid', 'job_id': 'job-1', 'lane': 'backfill'})
    module.get_sync_job = MagicMock(return_value={'job_id': 'job-1', 'status': job_status})
    module.update_sync_job = MagicMock(return_value={'job_id': 'job-1'})
    module.warm_rollout_cohorts = AsyncMock()
    module._run_sync_job_body = AsyncMock(return_value=module.JSONResponse(status_code=200, content={'status': 'body'}))
    module.SYNC_JOB_HANDLER_BUDGET_SECONDS = 0.05
    passthrough = module.run_blocking

    async def _stalling(executor, fn, *args, **kwargs):
        if stalled_fn_name and fn is getattr(module, stalled_fn_name, None):
            await asyncio.sleep(30)
        return await passthrough(executor, fn, *args, **kwargs)

    module.run_blocking = _stalling
    return module, saved_modules, request, fallback_calls


def _restore_sync_modules(saved_modules):
    sys.modules.pop('routers.sync', None)
    sys.modules.pop('utils.sync.legacy_segment_core', None)
    sys.modules.pop('utils.sync.ledger_completion', None)
    for name, original in saved_modules.items():
        if original is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = original


@pytest.mark.asyncio
async def test_route_preamble_stall_in_cohort_warm_ends_request_at_the_route_deadline():
    module, saved_modules, request, fallback_calls = _legacy_preamble_module('queued')
    request.json.return_value['kind'] = 'sync_reprocess'

    async def _warm_stalls(uid):
        await asyncio.sleep(30)

    module.warm_rollout_cohorts = _warm_stalls
    try:
        started = time.monotonic()
        response = await module.run_sync_job(request, task_retry_count=0)
        assert time.monotonic() - started < 5
        assert response.status_code == 409
        assert json.loads(response.body) == {'status': 'locked'}
        module._run_sync_job_body.assert_not_awaited()
        module.update_sync_job.assert_not_called()
        assert [call['reason'] for call in fallback_calls] == ['preamble_timeout']
    finally:
        _restore_sync_modules(saved_modules)


@pytest.mark.asyncio
async def test_cohort_warm_error_is_not_turned_into_a_success_response():
    module, saved_modules, request, fallback_calls = _legacy_preamble_module('queued')
    request.json.return_value['kind'] = 'sync_reprocess'
    module.warm_rollout_cohorts = AsyncMock(side_effect=RuntimeError('cohort read failed'))
    try:
        with pytest.raises(RuntimeError):
            await module.run_sync_job(request, task_retry_count=0)
        module._run_sync_job_body.assert_not_awaited()
        module.update_sync_job.assert_not_called()
        assert fallback_calls == []
    finally:
        _restore_sync_modules(saved_modules)
