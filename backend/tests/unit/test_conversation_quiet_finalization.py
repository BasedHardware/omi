"""Durable disconnect obligations exercise the real lifecycle admission fence."""

import asyncio

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.cloud import firestore
from starlette.websockets import WebSocketState

from database import conversation_finalization_jobs as jobs
from database import recording_sessions
from database import conversation_quiet_checks as checks
from database.go_conversation_purge import GO_SESSION_BINDING
from routers import conversation_finalization as worker
from services import conversation_finalization as service
from services import conversation_selfheal as selfheal
from routers.listen.contracts import ListenRequest
from routers.listen.runtime import ListenSessionRuntime
from utils.conversations import demand_processing, lifecycle, quiet_finalization as quiet
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

NOW = datetime(2026, 10, 22, tzinfo=timezone.utc)
ROW = ('users', 'synthetic', 'conversations', 'old')
SESSION = ('users', 'synthetic', 'recording_sessions', 'recording-old')
# Go binds an upload before its first words land, and writes null when it held none.
GO_BOUND = {GO_SESSION_BINDING: 'bss_upload'}
GO_LET_GO = {GO_SESSION_BINDING: None}


@pytest.fixture
def store(monkeypatch):
    db = StrictFirestore(
        {
            ROW: {
                'source': 'omi',
                'status': 'in_progress',
                'has_content': True,
                'transcript_segments': [{'text': 'synthetic fixture'}],
                'finished_at': NOW,
                'external_data': {'recording_session_id': 'recording-old'},
            },
            SESSION: {
                'uid': 'synthetic',
                'conversation_id': 'old',
                'recording_session_id': 'recording-old',
                'lifecycle_phase': 'in_progress',
                'lease_expires_at': NOW + timedelta(minutes=5),
            },
        }
    )
    monkeypatch.setattr(checks, '_now', lambda: NOW)
    monkeypatch.setattr(jobs, '_now', lambda: NOW)
    monkeypatch.setattr(quiet, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(quiet, 'is_listen_finalization_dispatch_configured', lambda: True)
    monkeypatch.setattr(lifecycle, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(lifecycle, 'is_listen_finalization_dispatch_configured', lambda: True)
    monkeypatch.setattr(quiet, 'should_skip_background_account_mutation', lambda *a, **k: False)
    monkeypatch.setattr(quiet, 'enqueue_listen_finalization_job', MagicMock())

    # Keep the actual lifecycle reducer and admission transaction. Only the
    # SDK/client wrapper and irrelevant projection side effect are omitted.
    def create(uid, conversation_id, **kwargs):
        return firestore.transactional(jobs._create_or_get_finalization_intent_txn)(
            db.transaction(),
            db.document('/'.join(ROW)),
            db.collection(jobs.FINALIZATION_JOBS_COLLECTION),
            uid,
            conversation_id,
            kwargs['requires_byok'],
            kwargs['finalization_admission'],
            checks._now(),
            trigger=kwargs['trigger'],
            recovery_cutoff=kwargs['recovery_cutoff'],
            account_deletion_ref=db.collection('account_deletions').document(uid),
            require_expired_recording_lease=kwargs.get('require_expired_recording_lease', False),
            allow_pilot_clock_fallback=kwargs.get('allow_pilot_clock_fallback', False),
            selfheal_pilot_id=kwargs.get('selfheal_pilot_id'),
            recording_sessions_collection=db.collection('users').document(uid).collection('recording_sessions'),
        )

    monkeypatch.setattr(jobs, 'create_or_get_finalization_intent', create)
    monkeypatch.setattr(lifecycle, 'enqueue_listen_finalization_job', MagicMock())

    monkeypatch.setattr(demand_processing, 'schedule', lambda *a, **k: False)
    return db


def _advance(monkeypatch, seconds):
    monkeypatch.setattr(checks, '_now', lambda: NOW + timedelta(seconds=seconds))
    monkeypatch.setattr(jobs, '_now', lambda: NOW + timedelta(seconds=seconds))


def _job(store):
    return store.rows[('conversation_finalization_jobs', checks.quiet_check_id('synthetic', 'old'))]


@pytest.mark.parametrize('source', ['omi', 'phone', 'desktop'])
def test_disconnect_before_deadline_arms_one_check_without_processing(store, monkeypatch, source):
    if source == 'desktop':
        monkeypatch.setattr(checks, 'ARM_QUIET_SOURCES', checks.ARM_QUIET_SOURCES | {'desktop'})
    store.rows[ROW]['source'] = source
    _advance(monkeypatch, 67)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    check = _job(store)
    assert len([p for p in store.rows if p[0] == 'conversation_finalization_jobs']) == 1
    assert check['due_at'] == NOW + timedelta(seconds=120)
    assert check['dispatch_generation'] == 1
    assert store.rows[ROW]['status'] == 'in_progress'
    assert 'finalization_job_id' not in store.rows[ROW]
    assert quiet.enqueue_listen_finalization_job.call_args.kwargs['schedule_at'] == int(check['due_at'].timestamp()) + 1


def test_new_identity_reconnect_does_not_orphan_old_conversation(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    # Another client identity owns another row; it cannot fence the old row.
    store.rows[('users', 'synthetic', 'conversations', 'new')] = {
        'status': 'in_progress',
        'external_data': {'recording_session_id': 'new-recording'},
    }
    _advance(monkeypatch, 120)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'deferred'
    assert store.rows[ROW]['status'] == 'in_progress'  # old lease still live
    _advance(monkeypatch, 301)
    gen = _job(store)['dispatch_generation']
    result = quiet.run(checks.quiet_check_id('synthetic', 'old'), gen, firestore_client=store)
    assert result == 'queued'
    processing_id = store.rows[ROW]['finalization_job_id']
    processing = store.rows[('conversation_finalization_jobs', processing_id)]
    assert processing['processing_trigger'] == 'server_recovery'
    assert store.rows[ROW]['status'] == 'processing'
    assert store.rows[('users', 'synthetic', 'conversations', 'new')]['status'] == 'in_progress'
    # A duplicate delivery and the reserved next wake both cannot mint a second job.
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), gen, firestore_client=store) == 'stale'
    next_gen = _job(store)['dispatch_generation']
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), next_gen, firestore_client=store) == 'done'
    assert store.rows[ROW]['finalization_revision'] == 1


@pytest.mark.parametrize('same_session', [True, False])
def test_reconnect_continuing_same_conversation_defers_without_finalize(store, monkeypatch, same_session):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    sid = 'recording-old' if same_session else 'recording-new'
    store.rows[ROW]['external_data']['recording_session_id'] = sid
    store.rows[ROW]['finished_at'] = NOW + timedelta(seconds=290)
    store.rows[('users', 'synthetic', 'recording_sessions', sid)] = {
        'uid': 'synthetic',
        'conversation_id': 'old',
        'recording_session_id': sid,
        'lifecycle_phase': 'in_progress',
        'lease_expires_at': NOW + timedelta(minutes=10),
    }
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'deferred'
    assert store.rows[ROW]['status'] == 'in_progress'
    assert 'finalization_job_id' not in store.rows[ROW]
    assert _job(store)['due_at'] >= NOW + timedelta(seconds=410)


def test_reconnect_between_check_and_admission_is_transactionally_fenced(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    request = quiet.lifecycle.request_finalization

    def reconnect(*args, **kwargs):
        store.rows[SESSION]['lease_expires_at'] = NOW + timedelta(minutes=10)
        return request(*args, **kwargs)

    monkeypatch.setattr(quiet.lifecycle, 'request_finalization', reconnect)
    assert (
        quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store)
        == 'refused_active_recording_session'
    )
    assert 'finalization_job_id' not in store.rows[ROW]


def test_crash_without_teardown_retains_due_obligation(store, monkeypatch):
    store.rows[ROW]['has_content'] = False
    store.rows[ROW]['transcript_segments'] = []
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    store.rows[ROW]['has_content'] = True
    store.rows[ROW]['transcript_segments'] = [{'text': 'synthetic later content'}]
    _advance(monkeypatch, 361)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'queued'
    assert store.rows[ROW]['finalization_revision'] == 1


@pytest.mark.parametrize('tail_committed', [False, True])
def test_quiet_check_preserves_archive_through_the_producer_lease(store, monkeypatch, tail_committed):
    row = store.rows[ROW]
    row.update(
        record_lane_owner='batch_live_v1',
        server_batch_only=True,
        server_batch_audio_received=True,
        has_content=False,
        transcript_segments=[],
        audio_files=[{'id': 'retained-audio'}],
    )
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    check_id = checks.quiet_check_id('synthetic', 'old')
    _advance(monkeypatch, 120)
    assert quiet.run(check_id, 1, firestore_client=store) == 'deferred'
    assert 'finalization_job_id' not in store.rows[ROW]

    if tail_committed:
        # The producer drained and published its final span while the wake was deferred.
        store.rows[ROW].update(
            has_content=True,
            server_batch_audio_start=1000,
            server_batch_audio_end=1002,
            listen_batch_producer={
                'version': 1,
                'phase': 'disconnected',
                'drained': True,
                'deadline_at': NOW + timedelta(seconds=120),
            },
        )
    _advance(monkeypatch, 301)
    gen = _job(store)['dispatch_generation']
    assert quiet.run(check_id, gen, firestore_client=store) == ('queued' if tail_committed else 'done')
    row = store.rows[ROW]
    if tail_committed:
        assert row['server_batch_audio_closed'] is True
        assert row['finalization_revision'] == 1
    else:
        assert _job(store)['status'] == 'quiet_done'
        assert 'server_batch_audio_closed' not in row
        assert 'finalization_job_id' not in row
        assert row['status'] == 'in_progress'
        assert row['audio_files'] == [{'id': 'retained-audio'}]


@pytest.mark.parametrize(
    'updates',
    [
        {'deleted': True},
        {'discarded': True},
        {'is_locked': True},
        {'deferred': True},
        {'status': 'completed'},
        {'processing_state': 'local_pending'},
        {'finalization_job_id': 'existing'},
        {'structured': {'title': 'protected'}},
    ],
)
def test_worker_preserves_guards(store, monkeypatch, updates):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    store.rows[ROW].update(updates)
    _advance(monkeypatch, 361)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'done'
    assert 'finalization_revision' not in store.rows[ROW]


def test_custom_quiet_timeout_cannot_be_shortened_by_fallback_admission(store, monkeypatch):
    quiet.arm('synthetic', 'old', 600, firestore_client=store)
    _advance(monkeypatch, 361)
    result = lifecycle.request_finalization(
        'synthetic',
        'old',
        has_byok_keys=False,
        trigger=quiet.ProcessingTrigger.SERVER_RECOVERY,
        require_cloud_tasks=True,
        recovery_cutoff=NOW + timedelta(seconds=61),
        firestore_client=store,
    )
    assert result['status'] == 'refused_not_quiet'
    assert 'finalization_job_id' not in store.rows[ROW]


def test_kill_switch_disables_new_and_already_scheduled_work(store, monkeypatch):
    monkeypatch.setenv('LISTEN_QUIET_FINALIZATION_ENABLED', 'false')
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    assert not any(p[0] == 'conversation_finalization_jobs' for p in store.rows)
    monkeypatch.setenv('LISTEN_QUIET_FINALIZATION_ENABLED', 'true')
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 361)
    monkeypatch.setenv('LISTEN_QUIET_FINALIZATION_ENABLED', 'false')
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'disabled'
    assert 'finalization_job_id' not in store.rows[ROW]


@pytest.mark.asyncio
@pytest.mark.parametrize('close_code', [1000, 1001, 1006, 1011])
@pytest.mark.parametrize('enabled', [True, False])
async def test_real_mono_teardown_arms_on_every_close(monkeypatch, close_code, enabled):
    # Minimal collaborators around the real teardown, including deletion gate.
    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = ListenRequest(
        websocket=SimpleNamespace(client_state=WebSocketState.DISCONNECTED), uid='synthetic'
    )
    runtime.state = SimpleNamespace(
        shutdown_event=asyncio.Event(),
        active=True,
        stt_terminal_failure=False,
        close_code=close_code,
        current_conversation_id='old',
        finalization_reason='retry',
    )
    runtime.conversation_creation_timeout = 120
    runtime.task_supervisor = SimpleNamespace(end_session=MagicMock(), drain_all=AsyncMock())
    runtime._finish_live_transcription = MagicMock()
    runtime._record_session_transcript_outcome = MagicMock()
    runtime.transcripts = SimpleNamespace(flush_translations=AsyncMock(), clear=MagicMock())
    runtime.receiver = SimpleNamespace(finish=MagicMock(), flush_multi_channel_tail=AsyncMock(), clear=MagicMock())
    runtime._flush_usage = AsyncMock()
    runtime.is_multi_channel = False
    runtime.language_observations = runtime.pusher_close = runtime.onboarding_handler = None
    runtime.speakers = SimpleNamespace(clear=MagicMock())

    resumed_metadata = {'recording_session_id': 'new-owner', 'retained': 'keep'}

    async def persist(fn, *args, **kwargs):
        if getattr(fn, '__name__', '') == '_account_deletion_blocks_owner_persistence':
            return False
        if getattr(fn, '__name__', '') == 'get_conversation':
            return {'source': 'omi', 'has_content': True, 'external_data': {'recording_session_id': 'old'}}
        if getattr(fn, '__name__', '') == 'update_conversation':
            updates = args[2]
            assert 'external_data' not in updates
            resumed_metadata['conversation_finalization_reason'] = updates[
                'external_data.conversation_finalization_reason'
            ]
            return True
        return fn(*args, **kwargs)

    runtime.persistence = SimpleNamespace(call=persist)
    monkeypatch.setenv('LISTEN_QUIET_FINALIZATION_ENABLED', str(enabled).lower())
    arm = MagicMock()
    monkeypatch.setattr(quiet, 'arm', arm)
    await runtime._teardown_components()
    assert arm.call_count == int(enabled)
    assert resumed_metadata == {
        'recording_session_id': 'new-owner',
        'retained': 'keep',
        'conversation_finalization_reason': 'retry',
    }


def test_account_deletion_fences_recovery_admission(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    store.rows[('account_deletions', 'synthetic')] = {'wipe_status': 'running'}
    _advance(monkeypatch, 361)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'account_pending_deletion'
    assert 'finalization_job_id' not in store.rows[ROW]


def test_byok_recovery_never_substitutes_platform_credentials(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, requires_byok=True, firestore_client=store)
    # A subsequent credential-free caller cannot erase the requirement.
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 361)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'blocked_byok'
    finalization = store.rows[('conversation_finalization_jobs', store.rows[ROW]['finalization_job_id'])]
    assert finalization['requires_byok'] is True
    assert finalization['status'] == 'blocked_byok'
    lifecycle.enqueue_listen_finalization_job.assert_not_called()


def test_reconnect_updates_quiet_timeout_without_losing_due_obligation(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    quiet.arm('synthetic', 'old', 600, firestore_client=store)
    _advance(monkeypatch, 361)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'deferred'
    assert _job(store)['due_at'] == NOW + timedelta(seconds=600)
    assert 'finalization_job_id' not in store.rows[ROW]


def test_opaque_worker_endpoint_runs_the_durable_check(store, monkeypatch):

    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 361)
    actual = quiet.run
    monkeypatch.setattr(quiet, 'run', lambda jid, gen: actual(jid, gen, firestore_client=store))
    app = FastAPI()
    app.include_router(worker.router)
    app.dependency_overrides[worker.verify_listen_finalization_cloud_tasks_oidc] = lambda: 0
    with TestClient(app) as client:
        response = client.post(
            '/v1/conversation-finalization-jobs/run',
            json={
                'job_id': checks.quiet_check_id('synthetic', 'old'),
                'dispatch_generation': 1,
            },
        )
    assert response.status_code == 200
    assert response.json()['status'] == 'queued'
    assert store.rows[ROW]['finalization_revision'] == 1


def test_missing_recording_lease_is_unknown_not_expired(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    del store.rows[SESSION]
    _advance(monkeypatch, 361)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'deferred'
    assert 'finalization_job_id' not in store.rows[ROW]
    result = lifecycle.request_finalization(
        'synthetic',
        'old',
        has_byok_keys=False,
        trigger=quiet.ProcessingTrigger.SERVER_RECOVERY,
        require_cloud_tasks=True,
        recovery_cutoff=NOW,
        require_expired_recording_lease=True,
        firestore_client=store,
    )
    assert result['status'] == 'refused_recording_lease_unknown'


def test_inline_listen_producer_persists_check_without_queue_bindings(store, monkeypatch):
    monkeypatch.setattr(quiet, 'is_listen_finalization_dispatch_enabled', lambda: False)
    monkeypatch.setattr(quiet, 'is_listen_finalization_dispatch_configured', lambda: False)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    assert _job(store)['status'] == checks.QUIET_CHECK_STATUS
    assert _job(store)['reconcile_after_at'] == NOW + timedelta(seconds=120)
    quiet.enqueue_listen_finalization_job.assert_not_called()
    # The Cloud Run worker/reconciler, with existing queue bindings, owns the wake.
    monkeypatch.setattr(quiet, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(quiet, 'is_listen_finalization_dispatch_configured', lambda: True)
    _advance(monkeypatch, 301)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'queued'
    assert store.rows[ROW]['finalization_revision'] == 1


def test_kill_switch_restores_legacy_admission_for_a_stamped_long_quiet_window(store, monkeypatch):
    quiet.arm('synthetic', 'old', 14400, firestore_client=store)
    monkeypatch.setenv('LISTEN_QUIET_FINALIZATION_ENABLED', 'false')
    _advance(monkeypatch, 3 * 3600)
    result = lifecycle.request_finalization(
        'synthetic',
        'old',
        has_byok_keys=False,
        trigger=quiet.ProcessingTrigger.SERVER_RECOVERY,
        require_cloud_tasks=True,
        recovery_cutoff=NOW + timedelta(hours=1),
        firestore_client=store,
    )
    assert result['status'] == 'queued'


@pytest.mark.parametrize('fails', [False, True])
def test_reconciler_owns_quiet_wakes_and_reports_failures(monkeypatch, fails):
    monkeypatch.setattr(service.jobs_db, 'get_finalization_replay_oldest_overdue_age_seconds', lambda **kw: 0)
    monkeypatch.setattr(
        service.jobs_db,
        'get_finalization_job',
        lambda *args, **kw: {'status': 'waiting_quiet', 'dispatch_generation': 2},
    )
    monkeypatch.setattr(service.jobs_db, 'defer_finalization_replay', lambda *args, **kw: False)
    monkeypatch.setattr(checks, 'ensure_quiet_check_progress', lambda *args, **kw: False)

    monkeypatch.setattr(service.jobs_db, 'recover_stranded_byok_jobs', lambda **kw: {'blocked': 0, 'errors': 0})
    monkeypatch.setattr(service, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(service, 'is_listen_finalization_tasks_configured', lambda: True)
    monkeypatch.setattr(service, '_publish_job_metrics', lambda **kw: None)
    monkeypatch.setattr(
        service.jobs_db,
        'get_finalization_replay_candidates',
        lambda **kw: [
            {'job_id': 'quiet-synthetic', 'kind': checks.QUIET_CHECK_KIND, 'dispatch_generation': 1},
        ],
    )
    run = MagicMock(side_effect=RuntimeError('synthetic') if fails else None, return_value='deferred')
    monkeypatch.setattr(quiet, 'run', run)
    result = service.reconcile_listen_finalization_jobs()
    run.assert_called_once_with('quiet-synthetic', 1, firestore_client=None)
    assert result['error'] == int(fails)
    assert result['enqueue_failed'] == 0
    assert result['requeued'] == 0
    assert result['advanced'] == int(not fails)


def test_fast_and_legacy_sweeps_have_independent_cursors(store):
    assert jobs.advance_in_progress_content_sweep_cursor(
        0,
        'users/synthetic/conversations/old',
        quiet=True,
        firestore_client=store,
    )
    fast = jobs.get_in_progress_content_sweep_cursor(quiet=True, firestore_client=store)
    legacy = jobs.get_in_progress_content_sweep_cursor(firestore_client=store)
    assert fast['generation'] == 1
    assert legacy['generation'] == 0
    assert legacy['resume_after_path'] is None


def test_legacy_markerless_content_with_unknown_lease_still_has_recovery(store, monkeypatch):
    store.rows[ROW]['has_content'] = False
    del store.rows[SESSION]
    _advance(monkeypatch, 3 * 3600)
    result = lifecycle.request_finalization(
        'synthetic',
        'old',
        has_byok_keys=False,
        trigger=quiet.ProcessingTrigger.SERVER_RECOVERY,
        require_cloud_tasks=True,
        recovery_cutoff=NOW + timedelta(hours=1),
        firestore_client=store,
    )
    assert result['status'] == 'queued'


@pytest.mark.parametrize('elapsed', [120, 301])
def test_cutover_fences_retire_successor_instead_of_rewaking_forever(store, monkeypatch, elapsed):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    quiet.enqueue_listen_finalization_job.reset_mock()
    monkeypatch.setattr(quiet, 'should_skip_background_account_mutation', lambda *a, **kw: True)
    _advance(monkeypatch, elapsed)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'account_fenced'
    assert _job(store)['status'] == 'quiet_done'
    quiet.enqueue_listen_finalization_job.assert_not_called()
    assert 'finalization_job_id' not in store.rows[ROW]


def test_empty_expired_check_returns_durable_cleanup_obligation_only_in_serve(store, monkeypatch):
    store.rows[ROW].update(has_content=False, transcript_segments=[])
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    result = checks.evaluate_quiet_check(
        checks.quiet_check_id('synthetic', 'old'),
        1,
        firestore_client=store,
        empty_storage_proof=lambda *args: True,
    )
    assert result['status'] == 'empty_ready'
    assert _job(store)['status'] == 'waiting_quiet'
    assert _job(store)['dispatch_generation'] == 2
    assert result['recording_session_id'] == 'recording-old'


@pytest.mark.parametrize('deleted', [True, False])
def test_empty_ready_uses_lifecycle_deletion_and_finishes_only_after_success(store, monkeypatch, deleted):
    store.rows[ROW].update(has_content=False, transcript_segments=[])
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    monkeypatch.setattr(quiet, '_empty_storage_proof', MagicMock(return_value=True))
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    cleanup = MagicMock(return_value=deleted)
    process = MagicMock(side_effect=AssertionError('empty row must not get paid processing'))
    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', cleanup)
    monkeypatch.setattr(lifecycle, 'request_finalization', process)
    result = quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store)
    assert result == ('empty_deleted' if deleted else 'deferred')
    assert cleanup.call_args.kwargs['require_expired_recording_lease'] is True
    assert _job(store)['status'] == ('quiet_done' if deleted else 'waiting_quiet')
    process.assert_not_called()


def test_quiet_deadline_and_recovery_admission_share_speech_clock_in_serve(store, monkeypatch):
    row = store.rows[ROW]
    row['last_speech_at'] = NOW - timedelta(minutes=5)
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'shadow')
    assert checks.quiet_deadline(row, 120, uid='synthetic') == NOW + timedelta(seconds=120)
    assert jobs.recovery_admission_refusal('synthetic', row, NOW - timedelta(seconds=120)) == 'not_stale'
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    assert checks.quiet_deadline(row, 120, uid='synthetic') == NOW - timedelta(minutes=3)
    assert jobs.recovery_admission_refusal('synthetic', row, NOW - timedelta(seconds=120)) is None


def test_pilot_fallback_clock_is_flagged_and_attributed_in_durable_job(store, monkeypatch):
    from config.selfheal_pilot import PILOT_ID

    row = store.rows[ROW]
    row.pop('finished_at')
    row['updated_at'] = NOW - timedelta(minutes=10)
    store.rows[SESSION]['lease_expires_at'] = NOW - timedelta(seconds=1)
    monkeypatch.setenv('SELFHEAL_PILOT_ENABLED', 'false')
    assert jobs.recovery_admission_refusal('synthetic', row, NOW - timedelta(minutes=2)) == 'no_finished_at'

    monkeypatch.setenv('SELFHEAL_PILOT_ENABLED', 'true')
    monkeypatch.setattr(lifecycle, '_record_ledger_end', lambda *args, **kwargs: None)
    result = lifecycle.request_finalization(
        'synthetic',
        'old',
        has_byok_keys=False,
        trigger=quiet.ProcessingTrigger.SERVER_RECOVERY,
        require_cloud_tasks=True,
        recovery_cutoff=NOW - timedelta(minutes=2),
        allow_pilot_clock_fallback=True,
        selfheal_pilot_id=PILOT_ID,
        firestore_client=store,
    )

    assert result['status'] == 'queued'
    assert result['selfheal_pilot_id'] == PILOT_ID
    assert store.rows[('conversation_finalization_jobs', result['job_id'])]['selfheal_pilot_id'] == PILOT_ID

    # Replay after the admission transaction committed but the manifest was not confirmed.
    recovered = lifecycle.request_finalization(
        'synthetic',
        'old',
        has_byok_keys=False,
        trigger=quiet.ProcessingTrigger.SERVER_RECOVERY,
        require_cloud_tasks=True,
        recovery_cutoff=NOW - timedelta(minutes=2),
        allow_pilot_clock_fallback=True,
        selfheal_pilot_id=PILOT_ID,
        firestore_client=store,
    )
    assert recovered['job_id'] == result['job_id']
    assert recovered['selfheal_pilot_id'] == PILOT_ID
    assert not recovered['created']


from google.api_core.exceptions import InvalidArgument as FirestoreInvalidArgument


@pytest.mark.parametrize(
    'structured,refusal',
    [
        ({'title': 'Discussion notes'}, None),
        ({'title': 'Discussion 3'}, None),
        ({'title': 'Pilot budget'}, 'protected_content'),
        # A gist is content the minimum would drop, so it refuses admission.
        ({'title': 'Discussion notes', 'gist': 'Pilot budget approval'}, 'protected_content'),
        ({'title': 'Discussion notes', 'participants': [{'name': 'Alex'}]}, None),
        ({'title': 'Discussion notes', 'insights': [{'text': 'Budget is tight.'}]}, None),
        ({'title': 'Discussion notes', 'salience': 'highlight'}, None),
    ],
)
def test_recovery_admission_ignores_a_placeholder_title(store, monkeypatch, structured, refusal):
    """A placeholder-only row is admitted; a real title, a note body or a gist refuses it."""
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    row = store.rows[ROW]
    row['structured'] = structured
    row['last_speech_at'] = NOW - timedelta(minutes=5)
    assert jobs.recovery_admission_refusal('synthetic', row, NOW - timedelta(seconds=120)) == refusal


@pytest.mark.parametrize('legacy_finish', [None, NOW + timedelta(hours=1)])
def test_quiet_run_admits_speech_only_or_stale_heartbeat_row_once(store, monkeypatch, legacy_finish):
    """Exercise the whole check -> admission path, including its second quiet fence."""
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    row = store.rows[ROW]
    row['last_speech_at'] = NOW - timedelta(minutes=5)
    if legacy_finish is None:
        row.pop('finished_at')
    else:
        row['finished_at'] = legacy_finish
    store.rows[SESSION]['lease_expires_at'] = NOW - timedelta(seconds=1)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    job_id = checks.quiet_check_id('synthetic', 'old')
    assert quiet.run(job_id, 1, firestore_client=store) == 'queued'
    assert store.rows[ROW]['status'] == 'processing'
    assert store.rows[ROW]['finalization_revision'] == 1
    assert quiet.run(job_id, 1, firestore_client=store) == 'stale'
    assert quiet.run(job_id, _job(store)['dispatch_generation'], firestore_client=store) == 'done'
    assert store.rows[ROW]['finalization_revision'] == 1


def _oversized_write_rejection():
    from google.api_core.exceptions import InvalidArgument


def _size_limit_error(conversation_id: str) -> Exception:
    return FirestoreInvalidArgument(
        "400 Document 'projects/based-hardware/databases/(default)/documents/users/synthetic/"
        f"conversations/{conversation_id}' cannot be written because its size (1,048,679 bytes) "
        'exceeds the maximum allowed size of 1,048,576 bytes.'
    )


def test_oversized_row_is_closed_and_the_check_stops_instead_of_redelivering_forever(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 361)

    def refuse(error_uid, error_conversation_id, **kwargs):
        raise _size_limit_error(error_conversation_id)

    monkeypatch.setattr(lifecycle, 'request_finalization', refuse)
    closed = {}

    def record_close(
        uid, conversation_id, *, quiet_for=None, firestore_client=None, recovery_fences=None, recovery_cutoff=None
    ):
        closed['args'] = (uid, conversation_id, quiet_for)
        closed['client'] = firestore_client
        closed['recovery_fences'] = recovery_fences
        closed['recovery_cutoff'] = recovery_cutoff
        return 'closed'

    monkeypatch.setattr(lifecycle, 'close_oversized_in_progress_conversation', record_close)
    job_id = checks.quiet_check_id('synthetic', 'old')
    assert quiet.run(job_id, 1, firestore_client=store) == 'oversized_closed'
    uid, conversation_id, quiet_for = closed['args']
    assert (uid, conversation_id) == ('synthetic', 'old')
    # The terminal close must use the same client the check and admission used,
    # and re-assert the recovery fences the failed admission passed.
    assert closed['client'] is store
    assert closed['recovery_fences'] is True
    assert quiet_for is None
    # The terminal fence is the check's own recovery cutoff passed through as
    # an absolute instant: reconstructing it as a duration at close time would
    # shift the fence forward by the failed admission's latency.
    from models.conversation_continuity import continuation_timeout

    evaluated_at = NOW + timedelta(seconds=361)
    expected_cutoff = evaluated_at - timedelta(seconds=continuation_timeout(store.rows[ROW], 120))
    assert closed['recovery_cutoff'] == expected_cutoff
    job = _job(store)
    assert job['status'] == 'quiet_done'
    assert job['last_failure_code'] == 'document_size_limit'
    assert 'finalization_job_id' not in store.rows[ROW]
    # The successor wake this run dispatched before admission is now inert.
    assert quiet.run(job_id, job['dispatch_generation'], firestore_client=store) == 'stale'


def test_oversized_close_refusal_leaves_the_check_armed_for_the_next_replay(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 361)

    def refuse(error_uid, error_conversation_id, **kwargs):
        raise _size_limit_error(error_conversation_id)

    monkeypatch.setattr(lifecycle, 'request_finalization', refuse)
    monkeypatch.setattr(lifecycle, 'close_oversized_in_progress_conversation', lambda *a, **k: 'recent_write')
    fallback = MagicMock()
    monkeypatch.setattr(quiet, 'record_fallback', fallback)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'oversized_recent_write'
    # A refused close is ordinary fencing, not a degraded terminal: the fallback
    # metric must not count it.
    fallback.assert_not_called()
    assert _job(store)['status'] == 'waiting_quiet'
    assert _job(store)['dispatch_generation'] == 2


def test_size_rejection_naming_another_document_holds_the_check_without_touching_the_row(store, monkeypatch):
    """#23341 containment: any permanent size rejection must stop the 5xx storm.

    A 400 naming another document cannot be fixed by closing this conversation,
    so the check retires as held and the row keeps its in_progress status.
    """
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 361)
    monkeypatch.setattr(
        lifecycle,
        'request_finalization',
        lambda *a, **k: (_ for _ in ()).throw(_size_limit_error('other-conversation')),
    )
    close = MagicMock(side_effect=AssertionError("another document's rejection must not close this row"))
    monkeypatch.setattr(lifecycle, 'close_oversized_in_progress_conversation', close)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'document_size_limit'
    close.assert_not_called()
    job = _job(store)
    assert job['status'] == 'quiet_done'
    assert job['last_failure_code'] == 'document_size_limit'
    assert (
        job['reconcile_after_at'] is firestore.DELETE_FIELD
    )  # the fixture keeps the sentinel; Firestore drops the field
    assert store.rows[ROW]['status'] == 'in_progress'
    assert store.rows[ROW]['transcript_segments'] == [{'text': 'synthetic fixture'}]


@pytest.mark.parametrize(
    'error',
    [
        FirestoreInvalidArgument('400 some other 400'),
        ValueError('unrelated'),
    ],
)
def test_non_size_rejections_still_raise(store, monkeypatch, error):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 361)
    monkeypatch.setattr(lifecycle, 'request_finalization', lambda *a, **k: (_ for _ in ()).throw(error))
    with pytest.raises(type(error)):
        quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store)
    assert _job(store)['status'] == checks.QUIET_CHECK_STATUS


def test_worker_endpoint_acks_an_oversized_conversation_with_200(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 361)

    def refuse(*args, **kwargs):
        raise _size_limit_error('old')

    monkeypatch.setattr(quiet.lifecycle, 'request_finalization', refuse)
    monkeypatch.setattr(quiet.lifecycle, 'close_oversized_in_progress_conversation', lambda *a, **k: 'closed')
    actual = quiet.run
    monkeypatch.setattr(quiet, 'run', lambda jid, gen: actual(jid, gen, firestore_client=store))
    app = FastAPI()
    app.include_router(worker.router)
    app.dependency_overrides[worker.verify_listen_finalization_cloud_tasks_oidc] = lambda: 0
    payload = {'job_id': checks.quiet_check_id('synthetic', 'old'), 'dispatch_generation': 1}
    with TestClient(app) as client:
        first = client.post('/v1/conversation-finalization-jobs/run', json=payload)
        # Cloud Tasks redelivery of the same generation and the dispatched successor both ack.
        second = client.post('/v1/conversation-finalization-jobs/run', json=payload)
        successor = client.post(
            '/v1/conversation-finalization-jobs/run',
            json={'job_id': payload['job_id'], 'dispatch_generation': _job(store)['dispatch_generation']},
        )
    assert (first.status_code, first.json()['status']) == (200, 'oversized_closed')
    assert (second.status_code, second.json()['status']) == (200, 'stale')
    assert (successor.status_code, successor.json()['status']) == (200, 'stale')


@pytest.mark.parametrize('generation', ['1', 1.0, 2])
def test_stale_overdue_check_reserves_successor(store, monkeypatch, generation):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _job(store)['dispatch_generation'] = generation
    _advance(monkeypatch, 361)
    outcome = checks.evaluate_quiet_check(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store)
    assert outcome['status'] in {'stale', 'ready'}
    assert _job(store)['dispatch_generation'] == int(generation) + 1
    assert _job(store)['reconcile_after_at'] > checks._now()


def test_missing_conversation_retires_and_updates_timestamp(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    del store.rows[ROW]
    _advance(monkeypatch, 361)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'done'
    assert _job(store)['status'] == 'quiet_done'
    assert _job(store)['reconcile_after_at'] == firestore.DELETE_FIELD
    assert _job(store)['updated_at'] == checks._now()


def test_dispatch_unavailable_moves_due_index_forward(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 361)
    monkeypatch.setattr(quiet, 'is_listen_finalization_dispatch_configured', lambda: False)
    with pytest.raises(lifecycle.FinalizationDispatchUnavailable):
        quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store)
    assert _job(store)['dispatch_generation'] == 2
    assert _job(store)['reconcile_after_at'] > checks._now()
    assert store.rows[ROW]['status'] == 'in_progress'
    assert 'finalization_job_id' not in store.rows[ROW]
    # The shared replay successor recovers once queue bindings return.
    monkeypatch.setattr(quiet, 'is_listen_finalization_dispatch_configured', lambda: True)
    _advance(monkeypatch, 422)
    job_id = checks.quiet_check_id('synthetic', 'old')
    assert quiet.run(job_id, 2, firestore_client=store) == 'queued'
    assert store.rows[ROW]['status'] == 'processing'
    assert store.rows[ROW]['finalization_revision'] == 1
    assert quiet.run(job_id, 2, firestore_client=store) == 'stale'
    assert quiet.run(job_id, 3, firestore_client=store) == 'done'
    assert store.rows[ROW]['finalization_revision'] == 1


def test_stale_delivery_preserves_fresh_successor(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _job(store)['dispatch_generation'] = 3
    expected = dict(_job(store))
    assert (
        checks.evaluate_quiet_check(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store)['status']
        == 'stale'
    )
    assert _job(store) == expected


@pytest.mark.parametrize('generation', [None, 'bad', True, 1.5])
def test_malformed_quiet_generation_retires(store, monkeypatch, generation):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _job(store)['dispatch_generation'] = generation
    _advance(monkeypatch, 361)
    assert checks.ensure_quiet_check_progress(checks.quiet_check_id('synthetic', 'old'), firestore_client=store)
    assert _job(store)['status'] == 'quiet_done'
    assert _job(store)['reconcile_after_at'] == firestore.DELETE_FIELD


def test_replay_backoff_cannot_overwrite_newer_generation(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    candidate = dict(_job(store), job_id=checks.quiet_check_id('synthetic', 'old'))
    _advance(monkeypatch, 361)
    _job(store)['dispatch_generation'] = 2
    assert not jobs.defer_finalization_replay(candidate, firestore_client=store)
    assert _job(store)['reconcile_after_at'] == candidate['reconcile_after_at']
    _job(store)['dispatch_generation'] = 1
    assert jobs.defer_finalization_replay(candidate, firestore_client=store)
    assert _job(store)['reconcile_after_at'] > checks._now()


def test_repeated_arm_reuses_one_conversation_obligation(store):
    first = checks.arm_quiet_check('synthetic', 'old', 120, firestore_client=store)
    second = checks.arm_quiet_check('synthetic', 'old', 120, firestore_client=store)
    assert first['job_id'] == second['job_id']
    assert _job(store)['dispatch_generation'] == 1
    assert 'arm_outcome' not in _job(store)


@pytest.mark.parametrize('checkpoint', [None, 'invalid'])
def test_waiting_check_without_valid_checkpoint_reserves_wake(store, monkeypatch, checkpoint):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    if checkpoint is None:
        del _job(store)['reconcile_after_at']
    else:
        _job(store)['reconcile_after_at'] = checkpoint
    assert checks.ensure_quiet_check_progress(checks.quiet_check_id('synthetic', 'old'), firestore_client=store)
    assert _job(store)['dispatch_generation'] == 2
    assert _job(store)['reconcile_after_at'] > checks._now()


def test_stale_terminal_check_removes_even_future_checkpoint(store):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _job(store)['status'] = 'quiet_done'
    result = checks.evaluate_quiet_check(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store)
    assert result['status'] == 'stale'
    assert _job(store)['reconcile_after_at'] == firestore.DELETE_FIELD


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('v2', ['off', 'serve'])
@pytest.mark.parametrize('active', [False, True])
@pytest.mark.parametrize('shape', ['unowned', 'received', 'empty', 'unknown', 'tokens'])
def test_quiet_empty_exit_branch_matrix(store, monkeypatch, enabled, v2, active, shape):
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', str(enabled))
    monkeypatch.setenv('LIFECYCLE_V2_MODE', v2)
    row = store.rows[ROW]
    row.update(has_content=False, transcript_segments=[])
    if shape != 'unowned':
        row.update(record_lane_owner='batch_live_v1', server_batch_only=True, server_batch_audio_closed=True)
        if shape != 'unknown':
            row['server_batch_audio_received'] = shape == 'received'
        if shape == 'tokens':
            row['record_upload_sessions'] = {'pending': True}
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 121 if active else 301)
    before = dict(_job(store))
    result = checks.evaluate_quiet_check(
        checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store, empty_storage_proof=lambda *a: True
    )
    if (not enabled or shape != 'empty') and not active and v2 == 'off':
        assert result == {'status': 'done', 'reason': 'no_content'}
        assert _job(store) == {
            **before,
            'expires_at': checks._now() + timedelta(days=90),
            'status': 'quiet_done',
            'reconcile_after_at': firestore.DELETE_FIELD,
            'updated_at': checks._now(),
        }
    else:
        parked = enabled and not active and v2 == 'serve' and shape in {'received', 'unknown'}
        expected = 'done' if parked else ('deferred' if active else 'empty_ready')
        assert result['status'] == expected
        if expected == 'empty_ready' and shape in {'received', 'unknown', 'tokens'}:
            assert 'empty_exit' not in result
        if parked:
            assert result['exit'] == 'record_orphan_repair'
            assert _job(store)['status'] == 'quiet_done'
        else:
            assert _job(store)['dispatch_generation'] == 2
            assert _job(store)['due_at'] > checks._now()
    assert store.rows[ROW] == row


def test_quiet_received_never_calls_delete_even_in_v2_serve(store, monkeypatch):
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    store.rows[ROW].update(
        has_content=False,
        transcript_segments=[],
        record_lane_owner='batch_live_v1',
        server_batch_only=True,
        server_batch_audio_received=True,
        server_batch_audio_closed=True,
    )
    cleanup = MagicMock(side_effect=AssertionError('custody must never be deleted'))
    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', cleanup)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'done'
    assert _job(store)['last_failure_code'] == 'record_orphan_repair'
    cleanup.assert_not_called()


def test_quiet_empty_switch_is_dark_and_fail_closed(monkeypatch):
    monkeypatch.delenv('QUIET_EMPTY_EXIT_ENABLED', raising=False)
    assert not checks.quiet_empty_exit_enabled()
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'typo')
    assert not checks.quiet_empty_exit_enabled()


@pytest.mark.parametrize(
    'change',
    [
        {jobs.RETAINED_AT: NOW},
        {'record_upload_sessions': {'racing': True}},
        {'record_upload_failed': True},
        {'server_batch_audio_received': True},
        {'server_batch_audio_closed': False},
    ],
)
def test_quiet_empty_delete_rechecks_proven_empty_after_evaluation(store, monkeypatch, change):
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    row = store.rows[ROW]
    row.update(
        has_content=False,
        transcript_segments=[],
        record_lane_owner='batch_live_v1',
        server_batch_only=True,
        server_batch_audio_closed=True,
        server_batch_audio_received=False,
    )
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    calls = []

    def proof(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            row.update(change)
        return True

    monkeypatch.setattr(quiet, '_empty_storage_proof', proof)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'deferred'
    assert ROW in store.rows


@pytest.mark.parametrize('shape', ['token', 'raw_chunks'])
def test_unowned_expired_row_takes_base_path_without_storage_or_delete(store, monkeypatch, shape):
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'off')
    store.rows[ROW].update(has_content=False, transcript_segments=[])
    if shape == 'token':
        store.rows[ROW]['record_upload_sessions'] = {'pending': True}
    from utils.other import storage

    retained = [{'timestamp': 100, 'path': 'synthetic-retained-chunk', 'size': 20}] if shape == 'raw_chunks' else []
    listing = MagicMock(return_value=retained)
    monkeypatch.setattr(storage, 'list_audio_chunks', listing)
    raw_delete = MagicMock(side_effect=AssertionError('retained audio is immutable'))
    inventory = MagicMock(return_value=len(retained))
    monkeypatch.setattr(storage, 'delete_conversation_audio_files', raw_delete)
    monkeypatch.setattr(lifecycle, 'count_retained_raw_conversation_objects', inventory)
    proof = MagicMock(return_value=False)
    monkeypatch.setattr(quiet, '_empty_storage_proof', proof)
    cleanup = MagicMock(side_effect=AssertionError('base refuses this row'))
    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', cleanup)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'done'
    proof.assert_not_called()
    listing.assert_not_called()
    inventory.assert_not_called()
    cleanup.assert_not_called()
    raw_delete.assert_not_called()
    assert ROW in store.rows


@pytest.mark.parametrize('shape', ['lease_unknown', 'lease_invalid', 'markerless'])
def test_undecidable_quiet_check_has_terminal_named_exit(store, monkeypatch, shape):
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    store.rows[ROW].update(
        has_content=False,
        transcript_segments=[],
        record_lane_owner='batch_live_v1',
        server_batch_only=shape != 'markerless',
        server_batch_audio_closed=True,
        server_batch_audio_received=False,
    )
    if shape in {'lease_unknown', 'markerless'}:
        del store.rows[SESSION]
    elif shape == 'lease_invalid':
        store.rows[SESSION]['lease_expires_at'] = 'invalid'
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    jid = checks.quiet_check_id('synthetic', 'old')
    result = checks.evaluate_quiet_check(jid, 1, firestore_client=store)
    assert result == {'status': 'done', 'reason': 'operator_review', 'exit': 'record_orphan_repair'}
    assert _job(store)['status'] == 'quiet_done'
    assert _job(store)['dispatch_generation'] == 1
    # The narrow fixture retains DELETE_FIELD; production removes this index.
    assert _job(store).pop('reconcile_after_at') is firestore.DELETE_FIELD
    assert not checks.ensure_quiet_check_progress(jid, firestore_client=store)
    assert ROW in store.rows


def test_owned_empty_storage_refusal_restores_base_off_exit(store, monkeypatch):
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'off')
    store.rows[ROW].update(
        has_content=False,
        transcript_segments=[],
        record_lane_owner='batch_live_v1',
        server_batch_only=True,
        server_batch_audio_closed=True,
        server_batch_audio_received=False,
    )
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    proof = MagicMock(return_value=False)
    result = checks.evaluate_quiet_check(
        checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store, empty_storage_proof=proof
    )
    assert result == {'status': 'done', 'reason': 'no_content'}
    proof.assert_called_once()
    assert ROW in store.rows


@pytest.mark.parametrize('objects', [[], [{'timestamp': 100, 'path': 'synthetic-raw', 'size': 20}]])
def test_quiet_empty_storage_proof_reads_archive_and_raw(store, monkeypatch, objects):
    from utils.other import storage

    store.rows[('users', 'synthetic')] = {'private_cloud_sync_enabled': True}
    store.rows[ROW].update(record_lane_owner='batch_live_v1', private_cloud_sync_enabled=True)
    listing = MagicMock(return_value=objects)
    monkeypatch.setattr(storage, 'list_audio_chunks', listing)
    assert quiet._empty_storage_proof(store.transaction(), 'synthetic', 'old', firestore_client=store) is (not objects)
    listing.assert_called_once_with(
        'synthetic', 'old', max_count=4096, require_archive=True, include_raw=True, source_metadata=True
    )


def test_foreign_conversation_retires_python_quiet_check(store, monkeypatch):
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    store.rows[ROW].update(finalization_engine='go', finalization_owner_epoch=1)
    before = dict(store.rows[ROW])
    _advance(monkeypatch, 361)
    job_id = checks.quiet_check_id('synthetic', 'old')

    assert checks.evaluate_quiet_check(job_id, 1, firestore_client=store) == {
        'status': 'done',
        'reason': 'finalization_owned_elsewhere',
    }
    assert _job(store)['status'] == 'quiet_done'
    assert _job(store)['dispatch_generation'] == 1
    assert _job(store)['reconcile_after_at'] == firestore.DELETE_FIELD
    assert store.rows[ROW] == before


def _closed_v3_capture(row, *, audio):
    row.update(
        recording=True,
        terminal_no_derived_effects=True,
        record_lane_owner='batch_live_v1',
        server_batch_only=True,
        record_audio_closed=True,
        private_cloud_sync_enabled=True,
        has_content=audio,
        transcript_segments=[],
        server_batch_audio_received=audio,
    )
    if audio:
        row.update(server_batch_audio_start=1_790_000_000.0, server_batch_audio_end=1_790_000_019.2)


def test_closed_v3_audio_recovers_without_a_listen_close_marker(store, monkeypatch):
    _closed_v3_capture(store.rows[ROW], audio=True)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    job_id = checks.quiet_check_id('synthetic', 'old')
    _advance(monkeypatch, 121)
    assert quiet.run(job_id, 1, firestore_client=store) == 'deferred'
    assert 'finalization_job_id' not in store.rows[ROW]
    _advance(monkeypatch, 301)
    assert quiet.run(job_id, 2, firestore_client=store) == 'queued'
    row = store.rows[ROW]
    assert row['status'] == 'processing'
    assert row['server_batch_audio_closed'] is True
    assert row['terminal_no_derived_effects'] is True
    assert quiet.run(job_id, 2, firestore_client=store) == 'stale'


@pytest.mark.parametrize('lease', ['missing', 'invalid'])
def test_closed_empty_unknown_lease_parks_across_selfheal_and_history_expiry(store, monkeypatch, lease):
    _closed_v3_capture(store.rows[ROW], audio=False)
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'false')
    monkeypatch.setattr(selfheal, 'account_deletion_blocks_user_work', lambda uid: False)
    proof = MagicMock(return_value=True)
    monkeypatch.setattr(quiet, '_empty_storage_proof', proof)
    session = store.rows.pop(SESSION)
    if lease == 'invalid':
        store.rows[SESSION] = {**session, 'lease_expires_at': 'bad'}
    _advance(monkeypatch, 301)
    jid = checks.quiet_check_id('synthetic', 'old')

    def sweep():
        counters = {'errors': 0}
        selfheal._act_on_eligible(
            [{'uid': 'synthetic', 'conversation_id': 'old', 'data': store.rows[ROW], 'closed_batch_empty': True}],
            [],
            mode='heal',
            dry_run=False,
            uid_allowlist=None,
            stale_cutoff=checks._now(),
            request_finalization_fn=MagicMock(),
            firestore_client=store,
            counters=counters,
            now=checks._now(),
        )
        assert counters['errors'] == 0

    sweep()
    assert quiet.run(jid, 1, firestore_client=store) == 'done'
    assert _job(store)['status'] == 'quiet_done'
    assert _job(store)['last_failure_code'] == 'operator_review'
    assert _job(store)['reconcile_after_at'] is firestore.DELETE_FIELD
    assert store.rows[ROW]['closed_batch_lease_review_at'] == checks._now()
    sweep()
    assert _job(store)['dispatch_generation'] == 1
    del store.rows[jobs.FINALIZATION_JOBS_COLLECTION, jid]
    sweep()
    assert (jobs.FINALIZATION_JOBS_COLLECTION, jid) not in store.rows
    quiet.enqueue_listen_finalization_job.assert_called_once()
    proof.assert_not_called()
    store.rows[SESSION] = session
    sweep()
    assert _job(store)['status'] == 'waiting_quiet'
    assert store.rows[ROW]['closed_batch_lease_review_at'] is firestore.DELETE_FIELD


def test_closed_v3_empty_waits_for_storage_proof_then_deletes(store, monkeypatch):
    _closed_v3_capture(store.rows[ROW], audio=False)
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'false')
    monkeypatch.setattr(lifecycle.conversations_db, 'delete_conversation_photos', MagicMock())
    monkeypatch.setattr(lifecycle, '_log_retained_empty_recording_audio', MagicMock())
    monkeypatch.setattr(quiet, '_empty_storage_proof', MagicMock(side_effect=[False, True, True]))
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    job_id = checks.quiet_check_id('synthetic', 'old')
    _advance(monkeypatch, 121)
    assert quiet.run(job_id, 1, firestore_client=store) == 'deferred'
    quiet._empty_storage_proof.assert_not_called()
    _advance(monkeypatch, 301)
    monkeypatch.setattr(recording_sessions, '_now', checks._now)
    assert quiet.run(job_id, 2, firestore_client=store) == 'deferred'
    assert ROW in store.rows
    _advance(monkeypatch, 362)
    monkeypatch.setattr(recording_sessions, '_now', checks._now)
    assert quiet.run(job_id, 3, firestore_client=store) == 'empty_deleted'
    assert ROW not in store.rows


@pytest.mark.parametrize('audio', [True, False])
def test_retention_retires_previously_queued_check_without_work(store, monkeypatch, audio):
    row = store.rows[ROW]
    _closed_v3_capture(row, audio=audio)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    row[jobs.RETAINED_AT] = NOW
    before = dict(row)
    monkeypatch.setattr(quiet, '_empty_storage_proof', MagicMock(side_effect=AssertionError))
    quiet.enqueue_listen_finalization_job.reset_mock()
    job_id = checks.quiet_check_id('synthetic', 'old')
    assert not jobs.closed_batch_recovery(row)
    assert jobs.recovery_admission_refusal('synthetic', row, checks._now()) == 'retained_without_transcription'
    assert quiet.run(job_id, 1, firestore_client=store) == 'done'
    assert checks.arm_quiet_check('synthetic', 'old', 120, firestore_client=store) is None
    assert quiet.run(job_id, 1, firestore_client=store) == 'stale'
    assert store.rows[ROW] == before
    quiet.enqueue_listen_finalization_job.assert_not_called()
    lifecycle.enqueue_listen_finalization_job.assert_not_called()


@pytest.mark.parametrize('audio', [True, False])
def test_retention_after_quiet_evaluation_fences_final_transaction(store, monkeypatch, audio):
    row = store.rows[ROW]
    _closed_v3_capture(row, audio=audio)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    monkeypatch.setattr(recording_sessions, '_now', checks._now)
    monkeypatch.setattr(quiet, '_empty_storage_proof', MagicMock(return_value=True))
    before = dict(row)
    monkeypatch.setattr(quiet, '_dispatch', lambda check: store.rows[ROW].update({jobs.RETAINED_AT: NOW}))
    result = quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store)
    assert result == ('refused_retained_without_transcription' if audio else 'deferred')
    assert store.rows[ROW] == {**before, jobs.RETAINED_AT: NOW}
    lifecycle.enqueue_listen_finalization_job.assert_not_called()


@pytest.mark.parametrize('exit_enabled', ['true', 'false'])
@pytest.mark.parametrize('outcome', ['speech', 'silence'])
def test_the_quiet_check_stays_armed_until_go_settles(store, monkeypatch, exit_enabled, outcome):
    monkeypatch.setattr(lifecycle.conversations_db, 'delete_conversation_photos', MagicMock())
    monkeypatch.setattr(quiet, '_empty_storage_proof', MagicMock(return_value=True))
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', exit_enabled)
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    row = store.rows[ROW]
    row.update(has_content=False, transcript_segments=[], **GO_BOUND)
    job_id = checks.quiet_check_id('synthetic', 'old')
    quiet.arm('synthetic', 'old', 120, firestore_client=store)

    def run_at(seconds):
        _advance(monkeypatch, seconds)
        monkeypatch.setattr(recording_sessions, '_now', checks._now)
        generation = _job(store)['dispatch_generation']
        return quiet.run(job_id, generation, firestore_client=store)

    assert run_at(301) == 'deferred'
    assert ROW in store.rows
    assert _job(store)['status'] == 'waiting_quiet'

    if outcome == 'speech':
        row.update(has_content=True, transcript_segments=[{'text': 'recovered words'}], sync_content_revision=1)
    else:
        row.update(GO_LET_GO)
    assert run_at(362) == ('queued' if outcome == 'speech' else 'empty_deleted')
    if outcome == 'speech':
        assert row['status'] == 'processing'
    else:
        assert ROW not in store.rows


def test_a_sealed_v3_row_waits_for_go_then_is_deleted_when_silent(store, monkeypatch):
    monkeypatch.setattr(lifecycle.conversations_db, 'delete_conversation_photos', MagicMock())
    monkeypatch.setattr(quiet, '_empty_storage_proof', MagicMock(return_value=True))
    row = store.rows[ROW]
    _closed_v3_capture(row, audio=False)
    row.update(GO_BOUND)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    job_id = checks.quiet_check_id('synthetic', 'old')
    results = []
    for seconds in (301, 362, 423):
        _advance(monkeypatch, seconds)
        monkeypatch.setattr(recording_sessions, '_now', checks._now)
        results.append(quiet.run(job_id, len(results) + 1, firestore_client=store))
        if len(results) == 2:
            row.update(GO_LET_GO)
    assert results == ['deferred', 'deferred', 'empty_deleted']
    assert ROW not in store.rows


def test_the_quiet_check_still_hands_other_refusals_to_repair(store, monkeypatch):
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    store.rows[ROW].update(has_content=False, transcript_segments=[])
    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', MagicMock(return_value=False))
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'deferred'
    assert _job(store)['last_failure_code'] == 'record_orphan_repair'


def test_mobile_preview_delay_is_renewed_on_reconnect_but_does_not_delay_words(store, monkeypatch):
    store.rows[ROW].update(has_content=False, transcript_segments=[])
    assert quiet.arm('synthetic', 'old', 120, mobile_preview=True, firestore_client=store)
    assert checks.quiet_deadline(store.rows[ROW], 120) == NOW + timedelta(hours=1)
    monkeypatch.setattr(checks, '_now', lambda: NOW + timedelta(minutes=20))
    assert quiet.arm('synthetic', 'old', 120, mobile_preview=True, firestore_client=store)
    assert checks.quiet_deadline(store.rows[ROW], 120) == NOW + timedelta(minutes=80)
    store.rows[ROW]['has_content'] = True
    assert checks.quiet_deadline(store.rows[ROW], 120) == NOW + timedelta(seconds=120)


@pytest.mark.parametrize(
    'case', ['accepted', 'no_target', 'stale_target', 'deleted', 'account_deleted', 'discarded', 'missing']
)
def test_mobile_archive_marks_only_an_existing_bound_recording(store, monkeypatch, case):
    from database import mobile_batch_guard

    store.rows[ROW].update(has_content=False, transcript_segments=[], private_cloud_sync_enabled=True)
    if case == 'missing':
        del store.rows[ROW]
    elif case == 'deleted':
        store.rows[ROW]['deleted'] = True
    elif case == 'discarded':
        store.rows[SESSION]['lifecycle_phase'] = 'discarded'
    check = MagicMock(side_effect=PermissionError if case == 'account_deleted' else None)
    monkeypatch.setattr(mobile_batch_guard, 'assert_batch_write_allowed', check)
    cid = None if case == 'no_target' else 'wrong' if case == 'stale_target' else 'old'

    def upload():
        mobile_batch_guard.mark_archived('synthetic', 'recording-old', cid, firestore_client=store)

    if case == 'account_deleted':
        with pytest.raises(PermissionError):
            upload()
    else:
        upload()
        upload()
    if case in ('accepted', 'no_target'):
        assert store.rows[ROW]['mobile_batch_archived']
        assert not store.rows[ROW]['has_content']
        check.assert_called_once()
    else:
        assert not store.rows.get(ROW, {}).get('mobile_batch_archived')
        assert (ROW in store.rows) == (case != 'missing')


@pytest.mark.parametrize('late', ['silence', 'before_close', 'after_close', 'pending', 'self_delete', 'account_wipe'])
def test_preview_finish_before_or_after_journal(store, monkeypatch, late):
    from database import mobile_batch_guard

    metrics = MagicMock()
    warning = MagicMock()
    monkeypatch.setattr(checks, 'EMPTY_OUTCOMES', metrics)
    monkeypatch.setattr(quiet.logger, 'warning', warning)
    row = store.rows[ROW]
    _closed_v3_capture(row, audio=False)
    row['server_batch_audio_closed'] = True
    monkeypatch.setattr(lifecycle.conversations_db, 'delete_conversation_photos', MagicMock())
    monkeypatch.setattr(lifecycle, '_log_retained_empty_recording_audio', MagicMock())
    monkeypatch.setattr(quiet, '_empty_storage_proof', MagicMock(return_value=True))
    monkeypatch.setattr(mobile_batch_guard, 'assert_batch_write_allowed', MagicMock())
    monkeypatch.setattr(recording_sessions, '_now', checks._now)
    assert quiet.arm('synthetic', 'old', 120, mobile_preview=True, firestore_client=store)

    def receive():
        mobile_batch_guard.mark_archived('synthetic', 'recording-old', None, firestore_client=store)

    if late == 'before_close':
        receive()
    assert not lifecycle.delete_empty_recording_conversation(
        'synthetic', 'old', 'recording-old', allow_empty_server_batch=True, firestore_client=store
    )
    assert store.rows[SESSION]['lifecycle_phase'] == 'in_progress'
    assert not store.rows[ROW]['has_content']
    if late in ('self_delete', 'account_wipe'):
        del store.rows[ROW]
        if late == 'account_wipe':
            del store.rows[SESSION]
        receive()
        assert ROW not in store.rows
        return
    if late == 'after_close':
        receive()
    elif late == 'pending':
        store.rows[SESSION]['capture_end'] = {'pending_wals': 1}
    _advance(monkeypatch, 3601)
    monkeypatch.setattr(recording_sessions, '_now', checks._now)
    result = quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store)
    if late == 'silence':
        assert result == 'empty_deleted'
        assert not any('mobile_' in str(c) for c in metrics.labels.call_args_list)
        assert ROW not in store.rows
    else:
        assert result == 'done'
        assert _job(store)['last_failure_code'] == 'operator_review'
        assert _job(store)['status'] != 'waiting_quiet'
        assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'stale'
        assert not quiet.arm('synthetic', 'old', 120, firestore_client=store)
        disposition = 'mobile_pending_review' if late == 'pending' else 'mobile_archive_review'
        metrics.labels.assert_called_once_with(disposition=disposition, mode='serve')
        metrics.labels.return_value.inc.assert_called_once_with()
        warning.assert_called_once_with('event=quiet_finalization outcome=operator_review reason=%s', disposition)
        quiet._empty_storage_proof.assert_not_called()
        assert not store.rows[ROW]['has_content']
        if late == 'pending':
            store.rows[SESSION]['capture_end'] = {'pending_wals': 0}
            assert quiet.arm('synthetic', 'old', 120, firestore_client=store)


def test_mobile_archive_with_received_audio_is_not_operator_review(store, monkeypatch):
    metrics = MagicMock()
    warning = MagicMock()
    monkeypatch.setattr(checks, 'EMPTY_OUTCOMES', metrics)
    monkeypatch.setattr(quiet.logger, 'warning', warning)
    store.rows[ROW].update(
        has_content=False,
        transcript_segments=[],
        record_lane_owner='batch_live_v1',
        server_batch_only=True,
        server_batch_audio_closed=True,
        server_batch_audio_received=True,
        mobile_batch_archived=True,
    )
    assert quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'done'
    assert _job(store)['last_failure_code'] == 'record_orphan_repair'
    metrics.labels.assert_not_called()
    warning.assert_not_called()


def _quiet_wake(store):
    job_id = checks.quiet_check_id('synthetic', 'old')
    return quiet.run(job_id, _job(store)['dispatch_generation'], firestore_client=store)


@pytest.fixture
def desktop(store, monkeypatch):
    monkeypatch.setenv('QUIET_EMPTY_EXIT_ENABLED', 'true')
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'off')
    monkeypatch.setattr(checks, 'ARM_QUIET_SOURCES', checks.ARM_QUIET_SOURCES | {'desktop'})
    monkeypatch.setattr(recording_sessions, '_now', lambda: checks._now())
    monkeypatch.setattr(quiet, '_empty_storage_proof', MagicMock(return_value=True))
    monkeypatch.setattr(quiet, 'account_deletion_blocks_user_work', lambda *a, **k: False)
    store.rows[ROW]['source'] = 'desktop'
    return store


def test_desktop_job_creation_is_gated_until_workers_accept(store):
    store.rows[ROW]['source'] = 'desktop'
    assert quiet.arm('synthetic', 'old', 120, firestore_client=store) is False
    assert ('conversation_finalization_jobs', checks.quiet_check_id('synthetic', 'old')) not in store.rows


@pytest.mark.parametrize('content', ['empty', 'with_segments'])
def test_desktop_quiet_check_finalizes_content_and_leaves_empty_rows_open(desktop, monkeypatch, content):
    if content == 'empty':
        desktop.rows[ROW].update(has_content=False, transcript_segments=[])
    delete = MagicMock(side_effect=AssertionError('desktop empty-row deletion has no recorded David yes'))
    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', delete)
    quiet.arm('synthetic', 'old', 120, firestore_client=desktop)

    # The reconnect window: nothing closes the row while its recording lease is live.
    _advance(monkeypatch, 120)
    assert _quiet_wake(desktop) == 'deferred'
    assert desktop.rows[ROW]['status'] == 'in_progress'
    _advance(monkeypatch, 301)
    outcome = _quiet_wake(desktop)

    if content == 'empty':
        # Empty desktop rows stay open until extending automatic deletion to Mac
        # recordings has a recorded David yes.
        assert outcome == 'done'
        assert ROW in desktop.rows
        assert desktop.rows[ROW]['status'] == 'in_progress'
        assert desktop.rows[SESSION]['lifecycle_phase'] == 'in_progress'
        assert _job(desktop)['status'] == 'quiet_done'
        delete.assert_not_called()
        return
    assert outcome == 'queued'
    assert desktop.rows[ROW]['status'] == 'processing'
    assert desktop.rows[ROW]['finalization_revision'] == 1
    delete.assert_not_called()


@pytest.mark.parametrize('content', [False, True])
def test_desktop_reconnect_after_a_drop_keeps_its_recording(desktop, monkeypatch, content):
    if not content:
        desktop.rows[ROW].update(has_content=False, transcript_segments=[])
    quiet.arm('synthetic', 'old', 120, firestore_client=desktop)
    # The Mac is back on the same recording and renews its lease.
    _advance(monkeypatch, 301)
    desktop.rows[SESSION]['lease_expires_at'] = NOW + timedelta(minutes=10)
    assert _quiet_wake(desktop) == 'deferred'
    assert desktop.rows[ROW]['status'] == 'in_progress'
    assert 'finalization_job_id' not in desktop.rows[ROW]


@pytest.mark.parametrize(
    'registered',
    [
        {'record_upload_revision': 1, 'record_audio_closed': False},
        {'record_upload_sessions': {'pending': True}},
        {'record_lane_owner': 'batch_live_v1'},
        {'audio_files': [{'id': 'kept'}]},
        {'server_batch_audio_received': True},
    ],
)
def test_desktop_row_with_registered_audio_is_never_deleted_as_empty(desktop, monkeypatch, registered):
    desktop.rows[ROW].update(has_content=False, transcript_segments=[], **registered)
    cleanup = MagicMock(side_effect=AssertionError('registered audio has its own owner'))
    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', cleanup)
    quiet.arm('synthetic', 'old', 120, firestore_client=desktop)
    _advance(monkeypatch, 301)
    _quiet_wake(desktop)
    assert ROW in desktop.rows
    cleanup.assert_not_called()


def test_desktop_row_with_stored_audio_is_never_deleted_as_empty(desktop, monkeypatch):
    desktop.rows[ROW].update(has_content=False, transcript_segments=[])
    monkeypatch.setattr(quiet, '_empty_storage_proof', MagicMock(return_value=False))
    cleanup = MagicMock(side_effect=AssertionError('stored audio is not empty'))
    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', cleanup)
    quiet.arm('synthetic', 'old', 120, firestore_client=desktop)
    _advance(monkeypatch, 301)
    assert _quiet_wake(desktop) == 'done'
    assert ROW in desktop.rows


@pytest.mark.parametrize('proof', [True, False])
def test_lifecycle_v2_desktop_empty_row_is_never_deleted(desktop, monkeypatch, proof):
    desktop.rows[ROW].update(
        has_content=False,
        transcript_segments=[],
        listen_audio_writers={},
        listen_audio_revision=1,
    )
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    monkeypatch.setattr(quiet, '_empty_storage_proof', MagicMock(return_value=proof))
    cleanup = MagicMock(side_effect=AssertionError('desktop empty rows stay open without a David yes'))
    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', cleanup)
    quiet.arm('synthetic', 'old', 120, firestore_client=desktop)
    _advance(monkeypatch, 301)
    assert _quiet_wake(desktop) == 'done'
    assert ROW in desktop.rows
    cleanup.assert_not_called()


def test_lifecycle_v2_empty_ready_needs_storage_proof(store, monkeypatch):
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    store.rows[ROW].update(has_content=False, transcript_segments=[])
    proof = MagicMock(return_value=False)
    cleanup = MagicMock(side_effect=AssertionError('raw-live audio must never be deleted'))
    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', cleanup)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    result = checks.evaluate_quiet_check(
        checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store, empty_storage_proof=proof
    )
    assert result == {'status': 'repair', 'reason': 'record_orphan_repair', 'exit': 'record_orphan_repair'}
    assert _job(store)['last_failure_code'] == 'record_orphan_repair'
    proof.assert_called_once()
    assert ROW in store.rows
    cleanup.assert_not_called()


def test_lifecycle_v2_empty_delete_rechecks_storage_proof_in_transaction(store, monkeypatch):
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    store.rows[ROW].update(has_content=False, transcript_segments=[])
    calls = []

    def proof(*args, **kwargs):
        calls.append(True)
        return len(calls) == 1

    monkeypatch.setattr(quiet, '_empty_storage_proof', proof)
    quiet.arm('synthetic', 'old', 120, firestore_client=store)
    _advance(monkeypatch, 301)
    assert quiet.run(checks.quiet_check_id('synthetic', 'old'), 1, firestore_client=store) == 'deferred'
    assert len(calls) == 2
    assert ROW in store.rows


def test_desktop_recovery_admits_only_rows_a_quiet_check_armed(desktop):
    later = NOW + timedelta(seconds=301)
    assert jobs.recovery_admission_refusal('synthetic', desktop.rows[ROW], later) == 'source'
    quiet.arm('synthetic', 'old', 120, firestore_client=desktop)
    assert jobs.recovery_admission_refusal('synthetic', desktop.rows[ROW], later) is None


def test_go_owned_desktop_row_is_left_to_go(desktop):
    desktop.rows[ROW].update(finalization_engine='go', finalization_owner_epoch=1)
    assert quiet.arm('synthetic', 'old', 120, firestore_client=desktop) is False
