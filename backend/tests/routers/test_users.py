import asyncio
from contextvars import copy_context
from datetime import datetime, timedelta, timezone
import hashlib
import json
import threading
import types
from unittest.mock import AsyncMock, ANY, MagicMock, patch

from tests.support.billing_stripe import read_subscription_endpoint

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from config.plan_catalog import LADDER_V1_PRICE_BINDINGS, RECOGNIZED_STRIPE_PRICE_PLAN_TYPES
from routers import account_deletion as deletion_router
from routers import users as users_router
from services.users import data_export
from utils import byok, subscription as subscription_utils


class _FakeRequest:
    def __init__(self, payload):
        self._payload = payload
        self.state = types.SimpleNamespace()

    async def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload

    async def receive(self):
        await asyncio.Event().wait()


def _task_auth(retry_count=0):
    return users_router.AccountDeletionTaskAuthentication(retry_count=retry_count)


def test_delete_account_delegates_to_service():
    start_account_deletion = MagicMock(return_value={'status': 'ok', 'message': 'Account deletion started'})
    request = deletion_router.DeleteAccountRequest(reason='reason', reason_details='details')

    with patch.object(deletion_router.auth, 'enforce_account_deletion_http_access'), patch.object(
        deletion_router, 'start_account_deletion', start_account_deletion
    ):
        result = deletion_router.delete_account(request=request, uid='uid1')

    assert result == {'status': 'ok', 'message': 'Account deletion started'}
    start_account_deletion.assert_called_once_with(
        'uid1', reason='reason', reason_details='details', grace=False, erase_now=False
    )


def test_delete_account_forwards_explicit_grace_opt_in():
    start_account_deletion = MagicMock(return_value={'status': 'ok', 'message': 'Account deletion started'})

    with patch.object(deletion_router.auth, 'enforce_account_deletion_http_access'), patch.object(
        deletion_router, 'start_account_deletion', start_account_deletion
    ):
        result = deletion_router.delete_account(request=deletion_router.DeleteAccountRequest(), grace=True, uid='uid1')

    assert result == {'status': 'ok', 'message': 'Account deletion started'}
    start_account_deletion.assert_called_once_with(
        'uid1', reason=None, reason_details=None, grace=True, erase_now=False
    )


def test_delete_account_forwards_explicit_erase_now():
    start_account_deletion = MagicMock(
        return_value={
            'status': 'ok',
            'message': 'Account deletion started',
            'pending_deletion': False,
            'wipe_at': None,
        }
    )
    request = deletion_router.DeleteAccountRequest(erase_now=True)

    with patch.object(deletion_router.auth, 'enforce_account_deletion_http_access'), patch.object(
        deletion_router, 'start_account_deletion', start_account_deletion
    ):
        result = deletion_router.delete_account(request=request, uid='uid1')

    assert result['pending_deletion'] is False
    start_account_deletion.assert_called_once_with(
        'uid1', reason=None, reason_details=None, grace=False, erase_now=True
    )


def test_account_deletion_status_endpoint_returns_pending_deadline_and_loss_summary():
    payload = {
        'status': 'pending_deletion',
        'pending_deletion': True,
        'wipe_at': datetime(2026, 11, 11, tzinfo=timezone.utc),
        'loss_summary': {
            'held_recordings': 2,
            'held_audio_seconds': 300,
            'backlog_conversations': 4,
            'backlog_seconds': 600,
        },
    }
    with patch.object(deletion_router, 'account_deletion_status', return_value=payload):
        result = deletion_router.get_account_deletion_status_endpoint(uid='uid1')

    assert result == payload


def test_restore_account_endpoint_rejects_non_restorable_state():
    with patch.object(
        deletion_router, 'restore_account_deletion', return_value={'status': 'window_expired', 'restored': False}
    ):
        with pytest.raises(HTTPException) as exc:
            deletion_router.restore_account_deletion_endpoint(uid='uid1')

    assert exc.value.status_code == 409
    assert exc.value.detail == {'code': 'account_deletion_not_restorable', 'status': 'window_expired'}


def test_delete_account_maps_unexpected_service_error_to_500():
    start_account_deletion = MagicMock(side_effect=Exception('boom'))
    with patch.object(deletion_router.auth, 'enforce_account_deletion_http_access'), patch.object(
        deletion_router, 'start_account_deletion', start_account_deletion
    ):
        with pytest.raises(HTTPException) as exc:
            deletion_router.delete_account(request=deletion_router.DeleteAccountRequest(), uid='uid1')

    assert exc.value.status_code == 500
    assert exc.value.detail == 'Could not delete account. Please try again.'


def test_invalid_geolocation_is_ignored_without_cache_access():
    cache_read = MagicMock()
    cache_write = MagicMock()

    with patch.object(users_router, 'get_cached_user_geolocation', cache_read), patch.object(
        users_router, 'cache_user_geolocation', cache_write
    ):
        result = users_router.set_user_geolocation(
            users_router.GeolocationInput(latitude=90.1, longitude=0), uid='uid1'
        )

    assert result == {'status': 'ok', 'message': 'Location ignored because its coordinates are invalid.'}
    cache_read.assert_not_called()
    cache_write.assert_not_called()


def test_location_context_consent_requires_disclosure_before_enabling():
    with pytest.raises(HTTPException) as exc:
        users_router.set_location_context_consent(
            users_router.LocationContextConsentUpdate(enabled=True, disclosure_accepted=False), uid='uid1'
        )

    assert exc.value.status_code == 422


@pytest.mark.parametrize(('setting', 'armed'), [(None, False), ('false', False), ('true', False), ('false', True)])
def test_run_account_deletion_wipe_retries_failed_wipe(monkeypatch, setting, armed):
    from database import go_queue_erase as receipt

    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    if setting is None:
        monkeypatch.delenv('GO_QUEUE_ERASE_REQUIRED', raising=False)
    else:
        monkeypatch.setenv('GO_QUEUE_ERASE_REQUIRED', setting)
    setting_store = MagicMock(side_effect=RuntimeError('Firestore setting unavailable'))
    monkeypatch.setattr(receipt, 'account_deletion_firestore_client', setting_store)
    protected = setting == 'true' or armed
    calls = []

    async def run_wipe(*args, deadline, delivery_job_id, receive, request_timer):
        calls.append((users_router.run_deletion_wipe_with_lease, args))
        return False

    async def run_blocking(_executor, fn, *args, **kwargs):
        calls.append((fn, args))
        if fn is users_router.resolve_deletion_wipe_job_id:
            return {'outcome': 'resolved', 'uid': 'uid1', 'erase_armed': armed}
        if fn is users_router.try_acquire_job_run_lock:
            return 'lock-token'
        if fn is users_router.claim_deletion_wipe_for_task:
            assert kwargs == {'expected_job_id': 'job-1', 'protected': protected}
            return 'claimed'
        if fn is users_router.release_job_run_lock:
            return None
        raise AssertionError(f'unexpected function {fn}')

    monkeypatch.setattr(users_router, 'run_blocking', run_blocking)
    monkeypatch.setattr(users_router, 'run_deletion_wipe_with_lease', run_wipe)
    monkeypatch.setattr(users_router, 'get_account_deletion_tasks_max_attempts', lambda: 3)

    response = asyncio.run(
        users_router.run_account_deletion_wipe(_FakeRequest({'job_id': 'job-1'}), task_authentication=_task_auth())
    )

    assert response.status_code == 500
    assert json.loads(response.body) == {'status': 'retry'}
    lease = (users_router.ERASE_LEASE_SECONDS,) if protected else ()
    job = ('job-1',) if protected else ()
    assert calls == [
        (users_router.resolve_deletion_wipe_job_id, ('job-1',)),
        (users_router.try_acquire_job_run_lock, ('account-deletion:uid1', *lease)),
        (users_router.claim_deletion_wipe_for_task, ('uid1',)),
        (users_router.run_deletion_wipe_with_lease, ('uid1', 0, False, 'lock-token', *job)),
        (users_router.release_job_run_lock, ('account-deletion:uid1', 'lock-token')),
    ]
    setting_store.assert_not_called()


def test_run_account_deletion_wipe_consumes_final_failed_attempt(monkeypatch):
    monkeypatch.setenv('GO_QUEUE_ERASE_REQUIRED', 'false')
    background_args = []

    async def run_wipe(*args, deadline, delivery_job_id, receive, request_timer):
        background_args.append(args)
        return False

    async def run_blocking(_executor, fn, *args, **kwargs):
        if fn is users_router.resolve_deletion_wipe_job_id:
            return {'outcome': 'resolved', 'uid': 'uid1'}
        if fn is users_router.try_acquire_job_run_lock:
            return 'lock-token'
        if fn is users_router.claim_deletion_wipe_for_task:
            return 'claimed'
        if fn is users_router.release_job_run_lock:
            return None
        raise AssertionError(f'unexpected function {fn}')

    monkeypatch.setattr(users_router, 'run_blocking', run_blocking)
    monkeypatch.setattr(users_router, 'run_deletion_wipe_with_lease', run_wipe)
    monkeypatch.setattr(users_router, 'get_account_deletion_tasks_max_attempts', lambda: 2)

    response = asyncio.run(
        users_router.run_account_deletion_wipe(
            _FakeRequest({'job_id': 'job-1'}), task_authentication=_task_auth(retry_count=1)
        )
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'failed_final'}
    assert background_args == [('uid1', 1, True, 'lock-token')]


def test_run_account_deletion_wipe_defers_when_locked(monkeypatch):
    release = MagicMock()

    async def run_blocking(_executor, fn, *args, **kwargs):
        if fn is users_router.resolve_deletion_wipe_job_id:
            return {'outcome': 'resolved', 'uid': 'uid1'}
        if fn is users_router.try_acquire_job_run_lock:
            return None
        if fn is users_router.release_job_run_lock:
            release(*args)
            return None
        raise AssertionError(f'unexpected function {fn}')

    monkeypatch.setattr(users_router, 'run_blocking', run_blocking)

    response = asyncio.run(
        users_router.run_account_deletion_wipe(_FakeRequest({'job_id': 'job-1'}), task_authentication=_task_auth())
    )

    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'locked'}
    release.assert_not_called()


def test_run_account_deletion_wipe_drops_completed_job_without_mutation(monkeypatch):
    calls = []

    async def run_blocking(_executor, fn, *args, **kwargs):
        calls.append((fn, args))
        if fn is users_router.resolve_deletion_wipe_job_id:
            return {'outcome': 'completed', 'uid': None}
        raise AssertionError(f'unexpected function {fn}')

    monkeypatch.setattr(users_router, 'run_blocking', run_blocking)

    response = asyncio.run(
        users_router.run_account_deletion_wipe(_FakeRequest({'job_id': 'job-1'}), task_authentication=_task_auth())
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'dropped', 'reason': 'completed'}
    assert calls == [(users_router.resolve_deletion_wipe_job_id, ('job-1',))]


@pytest.mark.parametrize('outcome', ['missing', 'ambiguous'])
def test_run_account_deletion_wipe_drops_unknown_or_ambiguous_job_without_mutation(monkeypatch, outcome):
    calls = []

    async def run_blocking(_executor, fn, *args, **kwargs):
        calls.append((fn, args))
        if fn is users_router.resolve_deletion_wipe_job_id:
            return {'outcome': outcome, 'uid': None}
        raise AssertionError(f'unexpected mutating function {fn}')

    monkeypatch.setattr(users_router, 'run_blocking', run_blocking)

    response = asyncio.run(
        users_router.run_account_deletion_wipe(_FakeRequest({'job_id': 'job-1'}), task_authentication=_task_auth())
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'dropped', 'reason': outcome}
    assert calls == [(users_router.resolve_deletion_wipe_job_id, ('job-1',))]


def test_persisted_wipe_recovers_after_enqueue_crash_and_handler_runs_once(monkeypatch):
    """The durable marker bridges a lost enqueue acknowledgement without a duplicate wipe."""
    service_globals = deletion_router.start_account_deletion.__globals__
    state = {'status': None, 'job_id': None, 'enqueue_attempts': 0, 'wipe_runs': 0}

    def persist_intent(_uid):
        if state['job_id']:
            return {'wipe_job_id': state['job_id'], 'dispatch_claimed': False}
        state['status'] = 'deleting_auth'
        state['job_id'] = 'job-1'
        return {'wipe_job_id': state['job_id'], 'dispatch_claimed': True}

    def mark_started(_uid, job_id):
        assert job_id == state['job_id']
        state['status'] = 'pending'
        return True

    def mark_failed(_uid):
        state['status'] = 'failed'

    def enqueue_task(job_id):
        assert job_id == state['job_id']
        state['enqueue_attempts'] += 1
        if state['enqueue_attempts'] == 1:
            raise RuntimeError('lost create-task acknowledgement')

    users_db = types.SimpleNamespace(
        mark_user_deletion_wipe_intent=persist_intent,
        mark_user_deletion_wipe_started=mark_started,
        mark_user_deletion_wipe_failed=mark_failed,
        get_user_subscription=lambda _uid: None,
        get_pending_deletion_wipes=lambda limit=100: [
            {'uid': 'uid1', 'wipe_status': state['status'], 'wipe_job_id': state['job_id']}
        ],
        claim_deletion_wipe=lambda _uid: 'uid1',
    )
    monkeypatch.setitem(service_globals, 'users_db', users_db)
    monkeypatch.setitem(
        service_globals,
        'deletion_grace_db',
        types.SimpleNamespace(promote_grace_to_immediate=lambda _uid: None),
    )
    monkeypatch.setitem(service_globals, 'auth', types.SimpleNamespace(delete_account=lambda _uid: None))
    monkeypatch.setitem(service_globals, '_run_immediate_deletion_steps', lambda _uid: None)
    monkeypatch.setitem(service_globals, 'assert_account_deletion_permitted', lambda _uid: None)
    monkeypatch.setitem(service_globals, 'is_account_deletion_dispatch_enabled', lambda: True)
    monkeypatch.setitem(service_globals, 'enqueue_account_deletion_wipe', enqueue_task)

    assert deletion_router.start_account_deletion('uid1', erase_now=True)['status'] == 'ok'

    assert state == {'status': 'failed', 'job_id': 'job-1', 'enqueue_attempts': 1, 'wipe_runs': 0}

    reconcile = service_globals['reconcile_pending_deletion_wipes']
    assert reconcile() == {'requeued': 1, 'skipped': 0}
    assert state['enqueue_attempts'] == 2

    async def run_wipe(*args, deadline, delivery_job_id, receive, request_timer):
        state['wipe_runs'] += 1
        state['status'] = 'completed'
        return True

    async def run_blocking(_executor, fn, *args, **kwargs):
        if fn is users_router.resolve_deletion_wipe_job_id:
            if state['status'] == 'completed':
                return {'outcome': 'completed', 'uid': None}
            return {'outcome': 'resolved', 'uid': 'uid1'}
        if fn is users_router.try_acquire_job_run_lock:
            return 'lock-token'
        if fn is users_router.claim_deletion_wipe_for_task:
            return 'claimed'
        if fn is users_router.release_job_run_lock:
            return None
        raise AssertionError(f'unexpected function {fn}')

    monkeypatch.setattr(users_router, 'run_blocking', run_blocking)
    monkeypatch.setattr(users_router, 'run_deletion_wipe_with_lease', run_wipe)

    first = asyncio.run(
        users_router.run_account_deletion_wipe(_FakeRequest({'job_id': 'job-1'}), task_authentication=_task_auth())
    )
    duplicate = asyncio.run(
        users_router.run_account_deletion_wipe(
            _FakeRequest({'job_id': 'job-1'}), task_authentication=_task_auth(retry_count=1)
        )
    )

    assert json.loads(first.body) == {'status': 'done'}
    assert json.loads(duplicate.body) == {'status': 'dropped', 'reason': 'completed'}
    assert state['wipe_runs'] == 1


def test_run_account_deletion_wipe_drops_non_actionable_job(monkeypatch):
    async def run_blocking(_executor, fn, *args, **kwargs):
        if fn is users_router.resolve_deletion_wipe_job_id:
            return {'outcome': 'resolved', 'uid': 'uid1'}
        if fn is users_router.try_acquire_job_run_lock:
            return 'lock-token'
        if fn is users_router.claim_deletion_wipe_for_task:
            return 'not_actionable'
        if fn is users_router.release_job_run_lock:
            return None
        raise AssertionError(f'unexpected function {fn}')

    monkeypatch.setattr(users_router, 'run_blocking', run_blocking)

    response = asyncio.run(
        users_router.run_account_deletion_wipe(_FakeRequest({'job_id': 'job-1'}), task_authentication=_task_auth())
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'dropped', 'reason': 'not_actionable'}


def test_run_account_deletion_wipe_preserves_lock_on_cancel(monkeypatch):
    released = []

    async def run_wipe(*args, deadline, delivery_job_id, receive, request_timer):
        raise asyncio.CancelledError()

    async def run_blocking(_executor, fn, *args, **kwargs):
        if fn is users_router.resolve_deletion_wipe_job_id:
            return {'outcome': 'resolved', 'uid': 'uid1'}
        if fn is users_router.try_acquire_job_run_lock:
            return 'lock-token'
        if fn is users_router.claim_deletion_wipe_for_task:
            return 'claimed'
        if fn is users_router.release_job_run_lock:
            released.append(args)
            return None
        raise AssertionError(f'unexpected function {fn}')

    monkeypatch.setattr(users_router, 'run_blocking', run_blocking)
    monkeypatch.setattr(users_router, 'run_deletion_wipe_with_lease', run_wipe)

    try:
        asyncio.run(
            users_router.run_account_deletion_wipe(_FakeRequest({'job_id': 'job-1'}), task_authentication=_task_auth())
        )
    except asyncio.CancelledError:
        pass
    else:
        raise AssertionError('expected cancellation to propagate')

    assert released == []


def test_export_all_user_data_keeps_streaming_headers(monkeypatch):
    iter_export = MagicMock(return_value=iter(['{"ok": true}\n']))
    monkeypatch.setattr(users_router, 'iter_user_data_export', iter_export)

    response = users_router.export_all_user_data(uid='uid1')

    assert response.media_type == 'application/json'
    assert response.headers['content-disposition'] == 'attachment; filename="omi-export.json"'
    iter_export.assert_called_once_with('uid1', read_context=ANY)

    async def _consume():
        parts = []
        async for chunk in response.body_iterator:
            parts.append(chunk)
        return ''.join(parts)

    assert asyncio.run(_consume()) == '{"ok": true}\n'


def test_export_all_user_data_returns_500_before_streaming_headers_when_memory_preflight_fails(monkeypatch):
    def _failing_iter(_uid, *, include_archive=True):
        yield MagicMock(model_dump=MagicMock(return_value={'id': 'mem-ok'}))
        raise RuntimeError('canonical memory unavailable')

    monkeypatch.setattr(
        data_export,
        'MemoryService',
        MagicMock(return_value=MagicMock(iter_portability_export_memories=_failing_iter)),
    )
    app = FastAPI()
    app.include_router(users_router.router)
    app.dependency_overrides[users_router.auth.get_current_user_uid] = lambda: 'uid1'

    response = TestClient(app, raise_server_exceptions=False).get('/v1/users/export')

    assert response.status_code == 500
    assert 'content-disposition' not in response.headers


def test_task_assistant_prompt_contract_accepts_shipped_default_size_and_rejects_oversize():
    accepted = users_router.UpdateAssistantSettingsRequest(
        task={'analysis_prompt': 'x' * users_router.ASSISTANT_ANALYSIS_PROMPT_MAX_LENGTH}
    )

    assert len(accepted.task.analysis_prompt) == users_router.ASSISTANT_ANALYSIS_PROMPT_MAX_LENGTH
    with pytest.raises(ValueError):
        users_router.UpdateAssistantSettingsRequest(
            task={'analysis_prompt': 'x' * (users_router.ASSISTANT_ANALYSIS_PROMPT_MAX_LENGTH + 1)}
        )


def test_task_assistant_prompt_contract_counts_unicode_code_points():
    flag = '🇺🇸'
    prompt = flag * (users_router.ASSISTANT_ANALYSIS_PROMPT_MAX_LENGTH // len(flag) + 1)

    assert len(prompt) == users_router.ASSISTANT_ANALYSIS_PROMPT_MAX_LENGTH + 2
    with pytest.raises(ValueError):
        users_router.UpdateAssistantSettingsRequest(task={'analysis_prompt': prompt})


def test_update_person_name_missing_returns_404():
    # A well-formed PATCH for a nonexistent/stale person id must 404, not 500. update_person now
    # returns False for a missing person (instead of Firestore .update() raising NotFound).
    with patch.object(users_router, 'update_person', MagicMock(return_value=False)):
        with pytest.raises(HTTPException) as exc:
            users_router.update_person_name(person_id='missing', value='Alice', uid='uid1')

    assert exc.value.status_code == 404


def test_update_person_name_existing_returns_ok():
    update_person = MagicMock(return_value=True)
    with patch.object(users_router, 'update_person', update_person):
        result = users_router.update_person_name(person_id='p1', value='Alice', uid='uid1')

    assert result == {'status': 'ok'}
    update_person.assert_called_once_with('uid1', 'p1', 'Alice')


def _managed_allowance():
    from utils.subscription import TranscriptionAllowance

    return TranscriptionAllowance('managed', None, 'byok', limit_seconds=None)


@pytest.fixture(autouse=True)
def _stub_transcription_allowance(monkeypatch):
    """The subscription endpoint decorates every snapshot with the one allowance answer (S16).

    The resolver reads Firestore through its own bindings, which the per-test patches
    on `users_router.*` do not reach; these tests are about the snapshot itself, so the
    resolver is stubbed at the router seam. The one test that is about the decoration
    patches its own resolver over the stub. Both go through monkeypatch: a separate patch is undone
    first, and the test's undo then leaves the stub in the router for later files.
    """
    monkeypatch.setattr(users_router, 'resolve_transcription_allowance', MagicMock(return_value=_managed_allowance()))


@pytest.fixture(autouse=True)
def _no_play_history(monkeypatch):
    """Trial eligibility also reads Google Play history; these readers have none."""
    monkeypatch.setattr(users_router.play_subscriptions_db, 'is_play_customer', lambda uid: False)
    monkeypatch.setattr(users_router.play_subscriptions_db, 'remember_account_once', lambda *args: None)


@pytest.fixture
def real_subscription_authority(monkeypatch):
    """Synthetic BYOK/reviewer display plans still resolve real account entitlements."""
    authority = MagicMock(return_value=users_router.get_default_basic_subscription())
    monkeypatch.setattr(users_router.users_db, 'get_user_valid_subscription', authority)
    return authority


def test_byok_llm_only_subscription_meters_the_resolved_transcription_budget(real_subscription_authority):
    # The LLM identity does not determine the resolved transcription budget.
    from utils.subscription import TranscriptionAllowance

    basic_limits = users_router.PlanLimits(transcription_seconds=600)
    with patch.object(users_router.users_db, 'is_byok_active', MagicMock(return_value=True)), patch.object(
        users_router, 'request_has_llm_byok_key', MagicMock(return_value=True)
    ), patch.object(users_router, 'get_byok_key', MagicMock(return_value=None)), patch.object(
        users_router, 'get_basic_plan_limits', MagicMock(return_value=basic_limits)
    ), patch.object(
        users_router,
        'get_monthly_usage_for_subscription',
        MagicMock(return_value={'transcription_seconds': 120, 'words_transcribed': 500}),
    ), patch.object(
        users_router,
        'resolve_transcription_allowance',
        MagicMock(return_value=TranscriptionAllowance('managed', 480, 'plan_within_allowance', limit_seconds=600)),
    ):
        response = read_subscription_endpoint(request=Request({'type': 'http', 'headers': []}), uid='uid1')

    assert response.subscription.plan == users_router.PlanType.unlimited
    assert response.subscription.features == ['byok']
    # Chat/insights remain unlimited.
    assert response.subscription.limits.insights_gained is None
    assert response.insights_gained_used == 0
    assert response.insights_gained_limit == 0
    # Usage counts remain visible to released clients.
    assert response.subscription.limits.transcription_seconds == 600
    assert response.transcription_seconds_used == 120
    assert response.transcription_seconds_limit == 600
    assert response.subscription.limits.words_transcribed is None
    assert response.words_transcribed_limit == 0
    assert response.words_transcribed_used == 500
    assert response.cloud_screen_vectors is False
    real_subscription_authority.assert_called_once_with('uid1', provision=False)


def test_byok_llm_deepgram_subscription_returns_fully_unlimited_plan(real_subscription_authority):
    # With a validated x-byok-deepgram header the whole snapshot is unlimited,
    # including transcription (None in the catalog, wire 0).
    with patch.object(users_router.users_db, 'is_byok_active', MagicMock(return_value=True)), patch.object(
        users_router, 'request_has_llm_byok_key', MagicMock(return_value=True)
    ), patch.object(
        users_router, 'get_byok_key', MagicMock(side_effect=lambda p: 'dg-key' if p == 'deepgram' else None)
    ):
        response = read_subscription_endpoint(request=Request({'type': 'http', 'headers': []}), uid='uid1')

    assert response.subscription.plan == users_router.PlanType.unlimited
    assert response.subscription.features == ['byok']
    assert response.subscription.limits.transcription_seconds is None
    assert response.subscription.limits.words_transcribed is None
    assert response.transcription_seconds_used == 0
    assert response.transcription_seconds_limit == 0
    assert response.words_transcribed_limit == 0
    assert response.cloud_screen_vectors is False
    real_subscription_authority.assert_called_once_with('uid1', provision=False)


def test_marketplace_reviewer_subscription_endpoint_returns_unlimited_plan(real_subscription_authority):
    # Same missing import on the reviewer branch (routers/users.py:1193).
    with patch.object(users_router.users_db, 'is_byok_active', MagicMock(return_value=False)), patch.dict(
        users_router.os.environ, {'MARKETPLACE_APP_REVIEWERS': 'reviewer-uid'}
    ):
        response = read_subscription_endpoint(request=Request({'type': 'http', 'headers': []}), uid='reviewer-uid')

    assert response.subscription.plan == users_router.PlanType.unlimited
    assert response.subscription.limits.words_transcribed is None
    assert response.cloud_screen_vectors is False
    real_subscription_authority.assert_called_once_with('reviewer-uid', provision=False)


def test_subscription_endpoint_falls_back_to_basic_when_no_valid_subscription():
    # `get_default_basic_subscription` was called at routers/users.py:1220 without being
    # imported, so a user whose subscription is missing or expired got NameError -> 500
    # instead of the basic plan the branch exists to return.
    with patch.object(users_router.users_db, 'is_byok_active', MagicMock(return_value=False)), patch.object(
        users_router, 'get_user_subscription', MagicMock(return_value=None)
    ), patch.object(users_router, 'reconcile_basic_plan_with_stripe', AsyncMock()), patch.object(
        users_router, 'get_user_valid_subscription', MagicMock(return_value=None)
    ), patch.object(
        users_router, 'get_monthly_usage_for_subscription', MagicMock(return_value={})
    ), patch.object(
        users_router.users_db, 'get_stripe_customer_id', MagicMock(return_value=None)
    ), patch.object(
        users_router, 'get_paid_plan_definitions', MagicMock(return_value=[])
    ), patch.object(
        users_router, 'should_hide_subscription_ui', MagicMock(return_value=False)
    ), patch.object(
        users_router,
        'get_phone_call_quota_snapshot',
        MagicMock(return_value=MagicMock(to_client_dict=lambda: {'has_access': False, 'is_paid': False})),
    ), patch.object(
        users_router,
        'get_chat_quota_snapshot',
        MagicMock(return_value={'used': 0.0, 'limit': None, 'unit': 'questions', 'allowed': True, 'reset_at': None}),
    ):
        response = read_subscription_endpoint(
            request=Request({'type': 'http', 'headers': []}),
            uid='uid-without-subscription',
            x_app_platform='ios',
            x_app_version='1.0.0',
        )

    assert response.subscription.plan == users_router.PlanType.basic


def test_usage_quota_endpoint_reads_customer_firestore_like_desktop_enforcement():
    # GET /v1/users/me/usage-quota (routers/users.py:1386) is the desktop app's own
    # quota display and called get_chat_quota_snapshot() with no firestore_client,
    # which defaults to the compute-local project. enforce_desktop_chat_quota() --
    # the function that actually gates POST /v2/chat/completions -- always forces
    # get_customer_firestore_client(). On a named dev/desktop bundle those are two
    # different Firestore projects, so this endpoint could report `allowed: true`
    # for the same uid that the chat endpoint 402s (#11199).
    sentinel_customer_client = object()
    snapshot_mock = MagicMock(
        return_value={
            'plan': users_router.PlanType.basic,
            'used': 1.0,
            'limit': 30.0,
            'unit': 'questions',
            'allowed': True,
            'reset_at': None,
        }
    )
    with patch.object(users_router.users_db, 'is_byok_active', MagicMock(return_value=False)), patch.object(
        users_router, 'get_customer_firestore_client', MagicMock(return_value=sentinel_customer_client)
    ), patch.object(users_router, 'get_chat_quota_snapshot', snapshot_mock):
        users_router.get_user_chat_usage_quota(uid='uid1', x_app_platform='desktop')

    snapshot_mock.assert_called_once_with(
        'uid1',
        platform='desktop',
        firestore_client=sentinel_customer_client,
        provision=False,
        required_llm_provider='anthropic',
    )


def _mock_desktop_quota_storage(monkeypatch, *, enrolled, questions):
    customer_client = object()
    monkeypatch.setattr(users_router, 'get_customer_firestore_client', lambda: customer_client)
    monkeypatch.setattr(subscription_utils, 'get_customer_firestore_client', lambda: customer_client)

    def is_byok_active(uid, *, firestore_client=None):
        assert firestore_client is customer_client
        return enrolled

    monkeypatch.setattr(users_router.users_db, 'is_byok_active', is_byok_active)
    monkeypatch.setattr(
        subscription_utils.users_db,
        'get_user_valid_subscription',
        lambda *args, **kwargs: types.SimpleNamespace(plan=users_router.PlanType.basic),
    )
    monkeypatch.setattr(
        subscription_utils.user_usage_db,
        'get_monthly_chat_usage',
        lambda *args, **kwargs: {'questions': questions, 'cost_usd': 0.0, 'reset_at': 1_790_812_800},
    )


@pytest.mark.parametrize(
    'provider,enrolled,validated',
    [
        ('gemini', True, True),
        ('openrouter', True, True),
        ('openai', True, True),
        ('deepgram', True, True),
        ('anthropic', True, True),
        (None, True, True),
        ('anthropic', True, False),
        ('anthropic', False, True),
        (None, False, False),
    ],
)
@pytest.mark.parametrize('questions', [29, 30])
def test_desktop_usage_quota_matches_enforcement_for_enrolled_provider(
    monkeypatch, provider, enrolled, validated, questions
):
    """#19331: an enrolled Gemini key cannot fund desktop's Anthropic chat."""
    _mock_desktop_quota_storage(monkeypatch, enrolled=enrolled, questions=questions)

    def exercise_request():
        keys = {provider: 'fake-enrolled-key'} if provider else {}
        if validated:
            byok.set_validated_byok_keys(keys, uid='uid1')
        else:
            byok.set_byok_keys(keys)
        quota = users_router.get_user_chat_usage_quota(uid='uid1', x_app_platform='macos')
        if provider == 'anthropic' and enrolled and validated:
            subscription_utils.enforce_desktop_chat_quota('uid1', platform='macos')
            assert quota.allowed is True
            assert quota.limit is None
            assert quota.plan == 'Free (BYOK)'
        elif questions == 30:
            with pytest.raises(HTTPException) as exc:
                subscription_utils.enforce_desktop_chat_quota('uid1', platform='macos')
            assert exc.value.status_code == 402
            assert quota.allowed is False
            assert quota.used == exc.value.detail['used'] == 30
            assert quota.limit == exc.value.detail['limit'] == 30
            assert quota.reset_at == exc.value.detail['reset_at']
            assert quota.plan_type == users_router.PlanType.basic.value
        else:
            subscription_utils.enforce_desktop_chat_quota('uid1', platform='macos')
            assert quota.allowed is True
            assert quota.used == questions
            assert quota.limit == 30
            assert quota.plan_type == users_router.PlanType.basic.value

    copy_context().run(exercise_request)


@pytest.mark.parametrize('provider', ['gemini', 'anthropic', None])
def test_usage_quota_http_uses_the_validated_request_provider(monkeypatch, provider):
    """Exercise header validation and response serialization, not a mocked gate."""
    _mock_desktop_quota_storage(monkeypatch, enrolled=True, questions=30)
    key = 'fake-enrolled-key'
    state = {
        'active': True,
        'last_seen_at': datetime.now(timezone.utc),
        'fingerprints': {provider: hashlib.sha256(key.encode()).hexdigest()} if provider else {},
    }
    monkeypatch.setattr(byok, 'get_cached_byok_state', lambda uid: state)
    monkeypatch.setattr(users_router.auth, 'verify_token', lambda token, **_: 'uid1')

    async def authenticated_uid():
        return 'uid1'

    app = FastAPI()
    app.add_middleware(byok.BYOKMiddleware)
    app.dependency_overrides[users_router.auth.get_current_user_uid] = authenticated_uid
    app.add_api_route(
        '/v1/users/me/usage-quota', users_router.get_user_chat_usage_quota, response_model=users_router.ChatUsageQuota
    )
    headers = {'Authorization': 'Bearer fake-session', 'X-App-Platform': 'macos'}
    if provider:
        headers[byok.BYOK_HEADERS[provider]] = key
    with TestClient(app) as client:
        response = client.get('/v1/users/me/usage-quota', headers=headers)

    assert response.status_code == 200
    quota = response.json()
    assert quota['allowed'] is (provider == 'anthropic')
    assert quota['limit'] == (None if provider == 'anthropic' else 30)
    assert quota['used'] == (0 if provider == 'anthropic' else 30)


@pytest.mark.parametrize(
    'plan,expected_overage',
    [
        (users_router.PlanType.basic, False),
        (users_router.PlanType.plus, False),
        (users_router.PlanType.unlimited_v2, False),
        (users_router.PlanType.operator, True),
        (users_router.PlanType.unlimited, True),
        (users_router.PlanType.architect, True),
    ],
)
def test_usage_quota_endpoint_reports_catalog_exhaustion_policy(plan, expected_overage):
    # Desktop gates sends on this payload. Going past `limit` on an overage plan
    # accrues a charge rather than blocking (enforce_chat_quota returns without
    # raising), so `allowed: false` alone is not a block signal and the client
    # needs the catalog's own predicate to tell the two apart.
    snapshot_mock = MagicMock(
        return_value={
            'plan': plan,
            'used': 500.0,
            'limit': 500.0,
            'unit': 'questions',
            'allowed': False,
            'reset_at': 1_760_000_000,
        }
    )
    with patch.object(users_router.users_db, 'is_byok_active', MagicMock(return_value=False)), patch.object(
        users_router, 'get_customer_firestore_client', MagicMock(return_value=object())
    ), patch.object(users_router, 'get_chat_quota_snapshot', snapshot_mock):
        quota = users_router.get_user_chat_usage_quota(uid='uid1', x_app_platform='desktop')

    assert quota.is_overage_plan is expected_overage
    assert quota.allowed is False


def test_subscription_snapshot_carries_the_one_transcription_allowance_answer(real_subscription_authority):
    """The startup snapshot exposes exactly what the listen socket will enforce (free tier S16),
    resolved with the app platform standing in for the listen `source`."""
    from utils.subscription import TranscriptionAllowance

    seen: list[tuple[str, object]] = []

    def resolver(uid: str, source=None, **already_read) -> TranscriptionAllowance:
        seen.append((uid, source))
        return TranscriptionAllowance('on_device', 0, 'plan_allowance_exhausted')

    with patch.object(users_router.users_db, 'is_byok_active', MagicMock(return_value=True)), patch.object(
        users_router, 'request_has_llm_byok_key', MagicMock(return_value=True)
    ), patch.object(
        users_router, 'get_byok_key', MagicMock(side_effect=lambda p: 'dg-key' if p == 'deepgram' else None)
    ), patch.object(
        users_router, 'resolve_transcription_allowance', resolver
    ):
        response = read_subscription_endpoint(
            request=Request({'type': 'http', 'headers': []}), uid='uid1', x_app_platform='desktop'
        )

    assert seen == [('uid1', 'desktop')]
    assert response.transcription_allowance is not None
    assert response.transcription_allowance.model_dump() == {
        'mode': 'on_device',
        'remaining_seconds': 0,
        'reason': 'plan_allowance_exhausted',
        'monthly_cloud_minutes': True,
        'uploads_use_cloud_minutes': True,
    }

    assert response.cloud_screen_vectors is False
    real_subscription_authority.assert_called_once_with('uid1', provision=False)


@pytest.mark.parametrize('ladder_configured', [False, True])
@pytest.mark.parametrize('identity_version', [None, '1'])
@pytest.mark.parametrize('stored_price', [None, 'price_stale_firestore'])
@pytest.mark.parametrize(
    'real_plan,refreshed_price,expected_capability',
    [
        ('plus', 'price_ci_ladder_plus', False),
        ('plus', None, None),  # Stripe outage retains the snapshot but omits unknown capability.
        ('operator', 'price_ci_ladder_pro', True),
        ('architect', 'price_ci_ladder_architect', True),
        *[(plan.value, price, True) for price, plan in RECOGNIZED_STRIPE_PRICE_PLAN_TYPES.items()],
    ],
)
def test_subscription_snapshot_reuses_its_own_reads_for_the_allowance(
    monkeypatch, ladder_configured, identity_version, stored_price, real_plan, refreshed_price, expected_capability
):
    """The ordinary branch reads the valid subscription and the monthly usage once; the resolver
    gets exactly those, so the snapshot and the allowance cannot come from different reads."""
    from utils.subscription import TranscriptionAllowance

    for tier, price in [
        ('PLUS', 'price_ci_ladder_plus'),
        ('PRO', 'price_ci_ladder_pro'),
        ('ARCHITECT', 'price_ci_ladder_architect'),
    ]:
        if ladder_configured:
            monkeypatch.setenv(f'LADDER_V1_{tier}_MONTH_PRICE_ID', price)
        else:
            monkeypatch.delenv(f'LADDER_V1_{tier}_MONTH_PRICE_ID', raising=False)
    if not ladder_configured:
        for binding in LADDER_V1_PRICE_BINDINGS.values():
            monkeypatch.delenv(binding['env_var'], raising=False)
    if not ladder_configured and expected_capability is not None:
        expected_capability = True  # Existing paid catalog mode stays legacy.
    seen: list[dict] = []
    subscription = users_router.Subscription(
        plan=users_router.PlanType(real_plan),
        status=users_router.SubscriptionStatus.active,
        current_price_id=stored_price,
        stripe_subscription_id='sub_synthetic',
        current_period_end=int(datetime.now(timezone.utc).timestamp()) + 3600,
    )

    def resolver(uid: str, source=None, **already_read) -> TranscriptionAllowance:
        seen.append(already_read)
        return TranscriptionAllowance('managed', 5, 'plan_within_allowance')

    stripe_subscription = {'id': 'sub_synthetic', 'items': {'data': [{'price': {'id': refreshed_price}}]}}
    with patch.object(
        users_router.screen_vector_entitlements,
        'read_stripe_subscription',
        (
            MagicMock(return_value=stripe_subscription)
            if refreshed_price
            else MagicMock(side_effect=RuntimeError('Stripe unavailable'))
        ),
    ) as billed_identity, patch.object(
        users_router, 'should_show_new_plans', MagicMock(return_value=True)
    ), patch.object(
        users_router.users_db, 'is_byok_active', MagicMock(return_value=False)
    ), patch.object(
        users_router, 'get_user_subscription', MagicMock(return_value=subscription)
    ), patch.object(
        users_router, 'reconcile_basic_plan_with_stripe', AsyncMock()
    ), patch.object(
        users_router, 'get_user_valid_subscription', MagicMock(return_value=subscription)
    ), patch.object(
        users_router, 'get_monthly_usage_for_subscription', MagicMock(return_value={'transcription_seconds': 9})
    ), patch.object(
        users_router, 'get_paid_plan_definitions', MagicMock(return_value=[])
    ), patch.object(
        users_router, 'should_hide_subscription_ui', MagicMock(return_value=False)
    ), patch.object(
        users_router,
        'get_phone_call_quota_snapshot',
        MagicMock(return_value=MagicMock(to_client_dict=lambda: {'has_access': False, 'is_paid': False})),
    ), patch.object(
        users_router,
        'get_chat_quota_snapshot',
        MagicMock(return_value={'used': 0.0, 'limit': None, 'unit': 'questions', 'allowed': True, 'reset_at': None}),
    ), patch.object(
        users_router, 'resolve_transcription_allowance', resolver
    ), patch.object(
        # A legacy client is shown a remapped plan; the allowance must not see the remap.
        users_router,
        'wire_plan_for_client',
        MagicMock(return_value=users_router.PlanType.unlimited),
    ), patch.dict(
        users_router.os.environ, {'MARKETPLACE_APP_REVIEWERS': ''}
    ):
        response = read_subscription_endpoint(
            request=Request(
                {'type': 'http', 'headers': [] if identity_version is None else [(b'x-omi-plan-identity', b'1')]}
            ),
            uid='uid1',
            x_app_platform='ios',
            x_app_version='1.0.0',
        )
        users_router.wire_plan_for_client.assert_called_once_with(
            users_router.PlanType(real_plan), 'ios', '1.0.0', identity_version
        )

    assert [sorted(read) for read in seen] == [['byok_active', 'subscription', 'usage']]
    assert seen[0]['byok_active'] is False
    assert seen[0]['usage'] == {'transcription_seconds': 9}
    assert seen[0]['subscription'].plan is users_router.PlanType(real_plan)  # not the client-facing remap
    assert seen[0]['subscription'].current_price_id == (refreshed_price or stored_price)
    assert response.cloud_screen_vectors is expected_capability
    assert response.subscription.plan is users_router.PlanType.unlimited  # the remap still ships to the client
    assert response.transcription_allowance.remaining_seconds == 5
    billed_identity.assert_called_once_with('sub_synthetic')


def test_subscription_snapshot_survives_a_resolver_that_cannot_read_its_dependencies():
    """The real resolver never raises: a Firestore failure inside it becomes the free-path answer,
    and the snapshot the endpoint already built is still returned."""
    import utils.subscription as subscription_module

    with patch.object(
        subscription_module, 'get_byok_key', side_effect=RuntimeError('firestore unavailable')
    ), patch.object(users_router.users_db, 'is_byok_active', MagicMock(return_value=True)), patch.object(
        users_router, 'request_has_llm_byok_key', MagicMock(return_value=True)
    ), patch.object(
        users_router, 'get_byok_key', MagicMock(side_effect=lambda p: 'dg-key' if p == 'deepgram' else None)
    ), patch.object(
        users_router, 'resolve_transcription_allowance', subscription_module.resolve_transcription_allowance
    ), patch.object(
        users_router.users_db,
        'get_user_valid_subscription',
        MagicMock(side_effect=RuntimeError('subscription authority unavailable')),
    ), patch.object(
        users_router, 'record_fallback', MagicMock()
    ) as fallback:
        response = read_subscription_endpoint(
            request=Request({'type': 'http', 'headers': []}), uid='uid1', x_app_platform='desktop'
        )

    assert response.subscription.features == ['byok']  # the snapshot itself is intact
    assert response.cloud_screen_vectors is None
    assert 'cloud_screen_vectors' not in response.model_dump()
    fallback.assert_called_once_with(
        component='firestore_read',
        from_mode='subscription_capability',
        to_mode='unknown',
        reason='unavailable',
        outcome='degraded',
        log=users_router.logger,
    )
    assert response.transcription_allowance.model_dump() == {
        'mode': 'on_device',
        'remaining_seconds': 0,
        'reason': 'allowance_unavailable',
        'monthly_cloud_minutes': True,
        'uploads_use_cloud_minutes': True,
    }


def test_an_expired_paid_subscription_is_downgraded_to_basic_by_the_real_lookup(monkeypatch):
    """An expired paid plan gets Basic and no new cloud seconds."""
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    from tests.unit.cloud_admission_enrollment import enroll_everyone_named

    enroll_everyone_named(monkeypatch)
    import importlib.util
    import time

    import utils.subscription as subscription_module

    # A private copy of database/users.py, not registered in sys.modules: other suites leave a
    # mock over the real module's `get_user_valid_subscription`, and this test exists to run
    # the genuine one.
    spec = importlib.util.spec_from_file_location('database.users_genuine_copy', users_router.users_db.__file__)
    assert spec is not None and spec.loader is not None
    genuine_users_db = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(genuine_users_db)
    assert genuine_users_db.get_user_valid_subscription.__module__ == 'database.users_genuine_copy'

    expired_plus = users_router.Subscription(
        plan=users_router.PlanType.plus,
        status=users_router.SubscriptionStatus.active,
        current_period_end=int(time.time()) - 86_400,
    )
    with patch.object(genuine_users_db, 'get_user_subscription', MagicMock(return_value=expired_plus)), patch.object(
        subscription_module.users_db, 'get_user_valid_subscription', genuine_users_db.get_user_valid_subscription
    ), patch.object(subscription_module.users_db, 'is_byok_active', MagicMock(return_value=False)), patch.object(
        subscription_module, 'get_byok_key', MagicMock(return_value=None)
    ), patch.object(
        subscription_module.cloud_admission_grace, 'read_funding', return_value=(None, None, None)
    ), patch.dict(
        users_router.os.environ, {'MARKETPLACE_APP_REVIEWERS': ''}
    ):
        assert genuine_users_db.get_user_valid_subscription('expired-plus-uid').plan is users_router.PlanType.basic
        allowance = subscription_module.resolve_transcription_allowance('expired-plus-uid')
        remaining = subscription_module.get_remaining_transcription_seconds('expired-plus-uid')

    assert (allowance.mode, allowance.remaining_seconds, allowance.reason) == (
        'on_device',
        0,
        'plan_allowance_exhausted',
    )
    assert remaining == 0


def test_llm_only_byok_usage_is_for_display_and_does_not_fund_stt(monkeypatch):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    from tests.unit.cloud_admission_enrollment import enroll_everyone_named

    enroll_everyone_named(monkeypatch)
    import utils.subscription as subscription_module

    usage_reads = MagicMock(return_value={'transcription_seconds': 17_000})
    with patch.object(users_router.users_db, 'is_byok_active', MagicMock(return_value=True)), patch.object(
        users_router, 'request_has_llm_byok_key', MagicMock(return_value=True)
    ), patch.object(
        users_router, 'get_byok_key', MagicMock(side_effect=lambda p: 'llm-key' if p == 'openai' else None)
    ), patch.object(
        users_router, 'get_monthly_usage_for_subscription', usage_reads
    ), patch.object(
        users_router, 'resolve_transcription_allowance', subscription_module.resolve_transcription_allowance
    ), patch.object(
        subscription_module, 'get_byok_key', MagicMock(return_value=None)
    ), patch.object(
        subscription_module.users_db,
        'get_user_valid_subscription',
        MagicMock(
            return_value=users_router.Subscription(
                plan=users_router.PlanType.basic, status=users_router.SubscriptionStatus.active
            )
        ),
    ), patch.object(
        subscription_module, 'get_monthly_usage_for_subscription', usage_reads
    ), patch.object(
        subscription_module.cloud_admission_grace, 'read_funding', return_value=(None, None, None)
    ), patch.dict(
        users_router.os.environ, {'MARKETPLACE_APP_REVIEWERS': ''}
    ):
        response = read_subscription_endpoint(
            request=Request({'type': 'http', 'headers': []}), uid='uid1', x_app_platform='ios'
        )

    assert usage_reads.call_count == 1
    assert response.transcription_seconds_used == 17_000
    assert 'free_minutes_warning' not in response.model_dump()
    assert response.transcription_allowance.model_dump() == {
        'mode': 'on_device',
        'remaining_seconds': 0,
        'reason': 'plan_allowance_exhausted',
        'monthly_cloud_minutes': True,
        'uploads_use_cloud_minutes': True,
    }


def _route_dependency_names(path: str, method: str) -> list[str]:
    app = FastAPI()
    app.include_router(users_router.router)
    route = next(
        candidate
        for candidate in app.routes
        if getattr(candidate, 'path', None) == path and method in getattr(candidate, 'methods', set())
    )
    names: list[str] = []
    stack = [route.dependant]
    while stack:
        current = stack.pop()
        for dependency in getattr(current, 'dependencies', []) or []:
            names.append(getattr(dependency.call, '__name__', None))
            stack.append(dependency)
    return names


def test_get_memory_summary_rating_route_requires_auth():
    assert 'get_current_user_uid' in _route_dependency_names('/v1/users/analytics/memory_summary', 'GET')


def test_get_memory_summary_rating_returns_stored_score():
    rating_patch = patch.object(
        users_router, 'get_conversation_summary_rating_score', return_value={'uid': 'owner', 'value': 1}
    )
    owner_patch = patch.object(users_router.conversations_db, 'get_conversation_raw_snapshot', return_value={})
    marker_patch = patch('database.conversation_markers.deleted_ids', return_value=set())
    with rating_patch as fetch, owner_patch, marker_patch:
        result = users_router.get_memory_summary_rating(memory_id='mem-1', uid='owner')

    fetch.assert_called_once_with('mem-1')
    assert result == {'has_rating': True, 'rating': 1}


@pytest.mark.parametrize('stored_rating', [None, {'uid': 'another-owner', 'value': 1}])
def test_get_memory_summary_rating_without_an_owned_score(stored_rating):
    with patch.object(users_router, 'get_conversation_summary_rating_score', return_value=stored_rating):
        result = users_router.get_memory_summary_rating(memory_id='mem-1', uid='owner')

    assert result == {'has_rating': False}


@pytest.mark.parametrize(
    'owner_record',
    [
        None,
        {'deleted': True},
        {'pre_pairing_quarantined': True},
        {'home_hidden_reason': 'pre_account_untrusted_capture'},
    ],
)
def test_get_memory_summary_rating_requires_an_active_owner_record(owner_record):
    rating_patch = patch.object(
        users_router, 'get_conversation_summary_rating_score', return_value={'uid': 'owner', 'value': 1}
    )
    owner_patch = patch.object(
        users_router.conversations_db, 'get_conversation_raw_snapshot', return_value=owner_record
    )
    with rating_patch, owner_patch as read:
        result = users_router.get_memory_summary_rating(memory_id='mem-1', uid='owner')

    assert result == {'has_rating': False}
    fields = ['id', 'deleted', 'pre_pairing_quarantined', 'home_hidden_reason', 'recording']
    read.assert_called_once_with('owner', 'mem-1', field_paths=fields)


def test_chat_rating_reporting_requires_a_saved_owner_rating():
    update_patch = patch.object(users_router.chat_db, 'update_message_rating', return_value=None)
    score_patch = patch.object(users_router, 'set_chat_message_rating_score')
    report_patch = patch.object(users_router, 'record_chat_message_feedback')
    with update_patch as update, score_patch as score, report_patch as report:
        assert users_router.set_chat_message_analytics('message', 1, uid='owner') == {'status': 'ok'}

    update.assert_called_once_with('owner', 'message', 1)
    score.assert_not_called()
    report.assert_not_called()


@pytest.mark.parametrize(
    'payload',
    [
        {'completed': True},
        {'acquisition_source': 'Friend'},
        {'device_onboarding_completed': True},
        {'completed': False, 'acquisition_source': ''},
        {},
    ],
)
def test_onboarding_patch_writes_only_submitted_fields(payload):
    with patch.object(users_router, 'get_user_onboarding_state') as read, patch.object(
        users_router, 'set_user_onboarding_state'
    ) as write:
        result = users_router.update_onboarding_state(users_router.OnboardingStateUpdate(**payload), uid='owner')
    assert result == {'status': 'ok'}
    read.assert_not_called()
    write.assert_called_once_with('owner', payload)


def test_onboarding_patch_http_preserves_previous_completion(monkeypatch):
    state = {'completed': False, 'acquisition_source': '', 'future_field': 'keep'}
    monkeypatch.setattr(users_router, 'get_user_onboarding_state', lambda uid: dict(state))
    monkeypatch.setattr(users_router, 'set_user_onboarding_state', lambda uid, updates: state.update(updates))
    app = FastAPI()
    app.include_router(users_router.router)
    app.dependency_overrides[users_router.auth.get_current_user_uid] = lambda: 'fixture-owner'
    with TestClient(app) as client:
        completed = client.patch('/v1/users/onboarding', json={'completed': True})
        source = client.patch('/v1/users/onboarding', json={'acquisition_source': 'Friend'})
        tutorial = client.patch('/v1/users/onboarding', json={'device_onboarding_completed': True})
    assert completed.status_code == source.status_code == tutorial.status_code == 200
    assert completed.json() == {'status': 'ok', 'message': None}
    assert state == {
        'completed': True,
        'acquisition_source': 'Friend',
        'device_onboarding_completed': True,
        'future_field': 'keep',
    }


@pytest.mark.parametrize('reason', ['subscription_inactive', 'usage_invalid', 'allowance_unavailable'])
def test_closed_real_allowance_preserves_finite_snapshot_budget(monkeypatch, reason):
    import utils.subscription as subscription_module

    plan = users_router.PlanType.basic if reason == 'subscription_inactive' else users_router.PlanType.plus
    cap = 18_000 if plan is users_router.PlanType.basic else 90_000
    subscription = users_router.Subscription(plan=plan, status=users_router.SubscriptionStatus.active)
    monkeypatch.setattr(users_router.users_db, 'get_stripe_customer_id', lambda uid: None)
    monkeypatch.setattr(users_router.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.setattr(users_router, 'get_user_subscription', lambda uid: subscription)
    monkeypatch.setattr(users_router, 'reconcile_basic_plan_with_stripe', AsyncMock(return_value=None))
    monkeypatch.setattr(
        users_router,
        'get_user_valid_subscription',
        lambda uid: None if reason == 'subscription_inactive' else subscription,
    )
    monkeypatch.setattr(
        users_router,
        'get_monthly_usage_for_subscription',
        lambda uid: {'transcription_seconds': -1 if reason == 'usage_invalid' else 10},
    )
    monkeypatch.setattr(users_router, 'get_paid_plan_definitions', lambda *args, **kwargs: [])
    monkeypatch.setattr(users_router, 'should_hide_subscription_ui', lambda *args: False)
    monkeypatch.setattr(
        users_router,
        'get_phone_call_quota_snapshot',
        lambda *args, **kwargs: MagicMock(to_client_dict=lambda: {'has_access': False, 'is_paid': False}),
    )
    monkeypatch.setattr(
        users_router,
        'get_chat_quota_snapshot',
        lambda *args, **kwargs: {'used': 0.0, 'limit': None, 'unit': 'questions', 'allowed': True, 'reset_at': None},
    )
    monkeypatch.setattr(
        users_router, 'resolve_transcription_allowance', subscription_module.resolve_transcription_allowance
    )

    def allowance_key(provider):
        if reason == 'allowance_unavailable':
            raise RuntimeError('dependency unavailable')
        return None

    monkeypatch.setattr(subscription_module, 'get_byok_key', allowance_key)
    if reason == 'allowance_unavailable':
        monkeypatch.setattr(subscription_module.users_db, 'is_byok_active', lambda uid: True)
    monkeypatch.setenv('MARKETPLACE_APP_REVIEWERS', '')
    response = read_subscription_endpoint(
        # Shipped clients do not declare the new six-plan capability.
        request=Request({'type': 'http', 'headers': []}),
        uid='fixture-user',
        x_app_platform='ios',
        x_app_version='1.0.600',
    )
    assert response.transcription_allowance.model_dump() == {
        'mode': 'on_device',
        'remaining_seconds': 0,
        'reason': reason,
        'monthly_cloud_minutes': True,
        'uploads_use_cloud_minutes': True,
    }
    assert response.transcription_seconds_limit == cap
    assert response.subscription.limits.transcription_seconds == cap


@pytest.mark.parametrize('plan', [users_router.PlanType.plus, users_router.PlanType.unlimited_v2])
@pytest.mark.parametrize(
    'platform,version,identity,capable',
    [
        ('ios', '1.0.600', None, False),
        ('android', '1.0.600', '0', False),
        ('ios', '1.0.600', 'garbage', False),
        ('ios', '1.0.600', '1', True),
        ('android', '1.0.600', '1', True),
        ('macos', '0.12.196', None, False),
        ('macos', '0.12.197', None, True),
        ('windows', '1.0.35', None, False),
        ('windows', '1.0.35', '1', True),
        ('web', '0.1.0', None, True),
        (None, None, '1', False),
        ('unknown', '99.0.0', '1', False),
    ],
)
def test_subscription_http_negotiates_catalog_ids_before_response_validation(
    monkeypatch, plan, platform, version, identity, capable
):
    """Real HTTP/response model, wire gate and allowance; only storage is fake."""
    from utils import subscription as subscription_module

    subscription = users_router.Subscription(plan=plan, status=users_router.SubscriptionStatus.active)
    monkeypatch.setattr(users_router.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.setattr(users_router, 'get_user_subscription', lambda uid: subscription.model_copy())
    monkeypatch.setattr(users_router, 'get_user_valid_subscription', lambda uid: subscription.model_copy())
    monkeypatch.setattr(users_router, 'reconcile_basic_plan_with_stripe', AsyncMock(return_value=None))
    monkeypatch.setattr(users_router, 'get_monthly_usage_for_subscription', lambda uid: {'transcription_seconds': 10})
    monkeypatch.setattr(users_router, 'get_paid_plan_definitions', lambda *args, **kwargs: [])
    monkeypatch.setattr(users_router, 'should_hide_subscription_ui', lambda *args: False)
    monkeypatch.setattr(
        users_router,
        'get_phone_call_quota_snapshot',
        lambda *args, **kwargs: MagicMock(to_client_dict=lambda: {'has_access': True, 'is_paid': True}),
    )
    monkeypatch.setattr(
        users_router,
        'get_chat_quota_snapshot',
        lambda *args, **kwargs: {'used': 0.0, 'limit': None, 'unit': 'questions', 'allowed': True, 'reset_at': None},
    )
    monkeypatch.setattr(
        users_router, 'resolve_transcription_allowance', subscription_module.resolve_transcription_allowance
    )
    monkeypatch.setattr(subscription_module, 'get_byok_key', lambda provider: None)
    monkeypatch.setenv('MARKETPLACE_APP_REVIEWERS', '')
    app = FastAPI()
    app.add_api_route(
        '/v1/users/me/subscription',
        users_router.get_user_subscription_endpoint,
        response_model=users_router.UserSubscriptionResponse,
    )
    app.dependency_overrides[users_router.auth.get_current_user_uid_no_byok_validation] = lambda: 'fixture-user'
    headers = {
        k: v
        for k, v in {
            'X-App-Platform': platform,
            'X-App-Version': version,
            'X-Omi-Plan-Identity': identity,
        }.items()
        if v is not None
    }
    with TestClient(app) as client:
        response = client.get('/v1/users/me/subscription', headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body['subscription']['plan'] == (plan.value if capable else 'unlimited')
    # Remapping cannot change the real plan's budget or its enforcement answer.
    assert body['transcription_seconds_limit'] == (90_000 if plan is users_router.PlanType.plus else 0)
    assert body['transcription_allowance']['remaining_seconds'] == (
        89_990 if plan is users_router.PlanType.plus else None
    )


@pytest.mark.parametrize('kill_switch', [False, True])
@pytest.mark.parametrize('paid', [False, True])
def test_subscription_http_serves_the_cancel_flag_only_while_a_paid_cancellation_is_pending(
    monkeypatch, kill_switch, paid
):
    """#27543: a Basic row left with cancel_at_period_end blocked every checkout in both clients."""
    import time

    from utils import subscription as subscription_module

    now = int(time.time())
    subscription = users_router.Subscription(
        plan=users_router.PlanType.plus if paid else users_router.PlanType.basic,
        status=users_router.SubscriptionStatus.active,
        cancel_at_period_end=True,
        stripe_subscription_id='sub_fixture',
        current_period_end=now + 86400 if paid else now - 86400,
    )
    if kill_switch:
        monkeypatch.setenv('BILLING_SERVED_CANCEL_FLAG_FIX', 'false')
    else:
        monkeypatch.delenv('BILLING_SERVED_CANCEL_FLAG_FIX', raising=False)
    monkeypatch.setattr(users_router.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.setattr(users_router, 'get_user_subscription', lambda uid: subscription.model_copy())
    monkeypatch.setattr(users_router, 'get_user_valid_subscription', lambda uid: subscription.model_copy())
    monkeypatch.setattr(users_router, 'reconcile_basic_plan_with_stripe', AsyncMock(return_value=None))
    monkeypatch.setattr(users_router, 'get_monthly_usage_for_subscription', lambda uid: {'transcription_seconds': 10})
    monkeypatch.setattr(users_router, 'get_paid_plan_definitions', lambda *args, **kwargs: [])
    monkeypatch.setattr(users_router, 'should_hide_subscription_ui', lambda *args: False)
    monkeypatch.setattr(
        users_router,
        'get_phone_call_quota_snapshot',
        lambda *args, **kwargs: MagicMock(to_client_dict=lambda: {'has_access': True, 'is_paid': True}),
    )
    monkeypatch.setattr(
        users_router,
        'get_chat_quota_snapshot',
        lambda *args, **kwargs: {'used': 0.0, 'limit': None, 'unit': 'questions', 'allowed': True, 'reset_at': None},
    )
    monkeypatch.setattr(
        users_router, 'resolve_transcription_allowance', subscription_module.resolve_transcription_allowance
    )
    monkeypatch.setattr(subscription_module, 'get_byok_key', lambda provider: None)
    monkeypatch.setenv('MARKETPLACE_APP_REVIEWERS', '')
    app = FastAPI()
    app.add_api_route(
        '/v1/users/me/subscription',
        users_router.get_user_subscription_endpoint,
        response_model=users_router.UserSubscriptionResponse,
    )
    app.dependency_overrides[users_router.auth.get_current_user_uid_no_byok_validation] = lambda: 'fixture-user'
    with TestClient(app) as client:
        response = client.get('/v1/users/me/subscription', headers={'X-App-Platform': 'web', 'X-App-Version': '0.1.0'})
    assert response.status_code == 200
    assert response.json()['subscription']['cancel_at_period_end'] is (paid or kill_switch)


def test_wipe_yields_in_minute_25_unlocks_and_next_delivery_finishes(monkeypatch, caplog):
    asyncio.run(_exercise_wipe_redelivery(monkeypatch, caplog, cancel_during_commit=False))


@pytest.mark.parametrize('disconnect', [False, True], ids=['cancel-task', 'asgi-disconnect'])
def test_wipe_cancelled_mid_commit_keeps_lock_until_drain_and_next_delivery_finishes(monkeypatch, caplog, disconnect):
    asyncio.run(_exercise_wipe_redelivery(monkeypatch, caplog, cancel_during_commit=True, disconnect=disconnect))


def test_wipe_last_attempt_reschedules_before_ack_even_when_commit_outlives_reserve(monkeypatch, caplog):
    asyncio.run(_exercise_wipe_redelivery(monkeypatch, caplog, cancel_during_commit=True, timeout=True))


async def _exercise_wipe_redelivery(monkeypatch, caplog, *, cancel_during_commit, disconnect=False, timeout=False):
    """Real handler, worker, renewal loop, task claim and recursive page deletion."""
    from database import _client, users
    from services.users import account_deletion as wipe
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from tests.unit.test_delete_collection_recursive import _FakeFirestore, _FakeBatch

    owner, other = 'synthetic-owner', 'other'
    marker = ('account_deletions', owner)
    db = StrictFirestore({marker: {'wipe_status': 'pending', 'wipe_job_id': 'job-1'}}, require_begun=True)
    paths = {f'users/{owner}/items/{i}' for i in range(3)}
    other_path = f'users/{other}/items/0'
    store = _FakeFirestore(paths | {other_path})
    loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    committing = asyncio.Event()
    finish_commit = threading.Event()
    released = asyncio.Event()
    broken = asyncio.Event()
    observed = asyncio.Event()
    dispatched = asyncio.Event()
    lock_key = f'account-deletion:{owner}'
    lock = {}
    releases = []
    start = 1000.0
    now = [start]
    clock = types.SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr(wipe, 'time', clock)
    monkeypatch.setattr(users_router, 'monotonic', clock.monotonic)
    monkeypatch.setattr(users_router.rpc_deadline, 'now', clock.monotonic)
    monkeypatch.setattr(users_router, 'go_queue_erase_required', lambda: False)
    monkeypatch.setattr(wipe, 'go_queue_erase_required', lambda: False)
    monkeypatch.setattr(users_router, 'resolve_deletion_wipe_job_id', lambda job: {'outcome': 'resolved', 'uid': owner})

    def acquire(key):
        assert key == lock_key
        if key in lock:
            return None
        lock[key] = f'token-{len(releases) + 1}'
        return lock[key]

    def release(key, token):
        releases.append((key, token, len(store.commits), db.rows[marker]['wipe_status']))
        if lock.get(key) == token:
            del lock[key]
            loop.call_soon_threadsafe(released.set)

    monkeypatch.setattr(users_router, 'try_acquire_job_run_lock', acquire)
    monkeypatch.setattr(users_router, 'release_job_run_lock', release)
    monkeypatch.setattr(wipe, 'release_job_run_lock', release)
    monkeypatch.setattr(wipe, 'renew_job_run_lock', lambda key, token: lock.get(key) == token)
    monkeypatch.setattr(users, 'write_account_authority', lambda tx, ref, data, **kw: tx.update(ref, data))
    monkeypatch.setattr(
        users_router,
        'claim_deletion_wipe_for_task',
        lambda uid, **kwargs: users._claim_deletion_wipe_task_txn(
            db.transaction(), db.document('/'.join(marker)), timedelta(minutes=45), operation_id='test', **kwargs
        ),
    )
    monkeypatch.setattr(users, 'account_deletion_firestore_client', lambda: db)

    timers = []
    if timeout:

        async def capture_timer(*args, **kwargs):
            timers.append(kwargs['request_timer'])
            return await wipe.run_deletion_wipe_with_lease(*args, **kwargs)

        monkeypatch.setattr(users_router, 'run_deletion_wipe_with_lease', capture_timer)

    def dispatch(uid, job, *, after_drain=False):
        assert uid == owner and job == 'job-1'
        if timeout:
            assert after_drain and lock == {lock_key: 'token-1'}
            assert db.rows[marker]['wipe_status'] == 'running'
        else:
            assert not lock and not after_drain
            assert db.rows[marker]['wipe_status'] == 'retrying'
        loop.call_soon_threadsafe(dispatched.set)

    enqueue = MagicMock(side_effect=dispatch)
    monkeypatch.setattr(users_router, 'enqueue_deletion_wipe', enqueue)
    monkeypatch.setattr(wipe, 'enqueue_deletion_wipe', enqueue)
    for name in ('running', 'failed', 'completed'):
        monkeypatch.setattr(
            users, 'mark_user_deletion_wipe_' + name, lambda uid, name=name: db.rows[marker].update(wipe_status=name)
        )
    monkeypatch.setattr(users, 'heartbeat_user_deletion_wipe', lambda uid: None)
    monkeypatch.setattr(users, 'mark_user_deletion_auth_deleted', MagicMock())
    for step in (
        'acquire_destructive_operation',
        'finish_destructive_operation',
        '_cancel_subscription_for_account_deletion',
        'delete_agent_vm_for_account',
        'MessagingStore',
        'delete_account_credentials',
        'delete_user_caller_ids',
        'purge_owner_lake_content',
        'purge_user_conversation_index',
        '_delete_memory_maintenance_registry',
        'destroy_owner_lake_keys',
        '_emit_deletion_telemetry',
    ):
        monkeypatch.setattr(wipe, step, MagicMock())
    monkeypatch.setattr(wipe, 'resolve_preserved_plugin_app_ids_for_account', lambda *a, **k: frozenset())
    monkeypatch.setattr(wipe, 'purge_derived_user_data', lambda *a, **k: {})
    monkeypatch.setattr(wipe.directory_routing, 'directory_configured', lambda: False)
    monkeypatch.setattr(wipe.auth, 'delete_account', MagicMock())
    monkeypatch.setattr(wipe.play_publisher, 'purge_account_records', MagicMock())
    monkeypatch.setattr(wipe.account_deletion_recheck, 'run_t0_check', MagicMock())
    commit = _FakeBatch.commit

    def commit_page(batch):
        assert threading.get_ident() != loop_thread
        if cancel_during_commit and not store.commits:
            loop.call_soon_threadsafe(committing.set)
            finish_commit.wait()
        commit(batch)
        if not cancel_during_commit and len(store.commits) == 1:
            now[0] = start + 1441  # The first page finished in minute 25.

    monkeypatch.setattr(_FakeBatch, 'commit', commit_page)

    def delete_rows(uid, *, check_budget, preserved_plugin_app_ids):
        assert uid == owner and db.rows[marker]['wipe_status'] == 'running'
        assert lock == {lock_key: f'token-{len(releases) + 1}'}
        _client.delete_collection_recursive(
            store.collection('users').document(uid).collection('items'),
            client=store,
            batch_size=2,
            check_budget=check_budget,
        )
        return {'status': 'ok'}

    monkeypatch.setattr(users, 'delete_user_data', delete_rows)

    async def receive():
        await broken.wait()
        observed.set()
        return {'type': 'http.disconnect'}

    async def deliver(*, first_request=False):
        request = _FakeRequest({'job_id': 'job-1'})
        if first_request and disconnect:
            request.receive = receive
        request.state.omi_request_started_monotonic = now[0]
        request.state.omi_request_deadline_monotonic = now[0] + 3000  # Longer than the upstream limit.
        return await users_router.run_account_deletion_wipe(request, task_authentication=_task_auth(retry_count=99))

    with caplog.at_level('INFO', logger=wipe.logger.name):
        if cancel_during_commit:
            # Only the events order the race. Bound the wait if a regression strands the worker.
            async with asyncio.timeout(10):
                request_task = asyncio.create_task(deliver(first_request=True))
                try:
                    await committing.wait()
                    if timeout:
                        now[0] = start + 1470
                        timers[0].reschedule(loop.time())
                        response = await request_task
                        assert response.status_code == 200 and json.loads(response.body) == {'status': 'continue'}
                        enqueue.assert_called_once_with(owner, 'job-1', after_drain=True)
                    elif disconnect:
                        broken.set()
                        await observed.wait()
                    else:
                        request_task.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await request_task
                    duplicate = await deliver()
                    assert duplicate.status_code == 409 and json.loads(duplicate.body) == {'status': 'locked'}
                    assert lock == {lock_key: 'token-1'} and not releases
                    assert db.rows[marker]['wipe_status'] == 'running'
                    assert not store.commits and store.existing_docs == paths | {other_path}
                    assert wipe.acquire_destructive_operation.call_count == 1
                finally:
                    finish_commit.set()
                await released.wait()
                await dispatched.wait()
                if disconnect:
                    assert json.loads((await request_task).body) == {'status': 'continue'}
                assert enqueue.call_count == 1
        else:
            first = await deliver()
            assert first.status_code == 200 and json.loads(first.body) == {'status': 'continue'}
            users_router.enqueue_deletion_wipe.assert_called_once_with(owner, 'job-1')
            assert 'step=firestore_user_data' in caplog.text and owner not in caplog.text

        assert releases == [(lock_key, 'token-1', 1, 'retrying')]
        assert not lock and db.rows[marker]['wipe_status'] == 'retrying'
        assert db.rows[marker]['wipe_job_id'] == 'job-1'
        assert db.rows[marker]['wipe_no_progress'] == 0
        assert not db.rows[marker].get('wipe_attempts')
        assert store.list_calls == [(f'users/{owner}/items', 2)]
        assert len(store.deleted_paths) == 2 and store.existing_docs == {f'users/{owner}/items/2', other_path}
        wipe.account_deletion_recheck.run_t0_check.assert_not_called()
        second = await deliver()
    assert second.status_code == 200 and json.loads(second.body) == {'status': 'done'}
    assert releases == [(lock_key, 'token-1', 1, 'retrying'), (lock_key, 'token-2', 2, 'completed')]
    assert not lock and db.rows[marker]['wipe_status'] == 'completed'
    assert store.existing_docs == {other_path}
    assert len(store.deleted_paths) == 3 and set(store.deleted_paths) == paths
    assert wipe.acquire_destructive_operation.call_count == 2
    assert enqueue.call_count == 1
    assert wipe._cancel_subscription_for_account_deletion.call_count == 2
    wipe.account_deletion_recheck.run_t0_check.assert_called_once_with(owner)
