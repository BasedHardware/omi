from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest

from types import SimpleNamespace

from fastapi.responses import JSONResponse
from routers import sync
from utils.batch_pipeline import archive_followup
from tests.unit.test_sync_capture_time_skew import client, _default_skew, _filename  # noqa: F401
from utils.transcription_allowance import TranscriptionAllowance


@pytest.fixture
def basic_subscription(monkeypatch):
    monkeypatch.setattr(sync.users_db, 'get_user_valid_subscription', Mock(return_value=SimpleNamespace(plan='basic')))


@pytest.mark.parametrize(
    'phone,reason,status',
    [
        ('1', 'plan_allowance_exhausted', 202),
        (None, 'plan_allowance_exhausted', 429),
        ('0', 'plan_allowance_exhausted', 429),
        ('', 'plan_allowance_exhausted', 429),
        (' 1 ', 'plan_allowance_exhausted', 202),
        (None, 'subscription_inactive', 429),
        ('1', 'allowance_unavailable', 503),
        ('1', 'usage_invalid', 503),
    ],
)
@pytest.mark.parametrize('scope', ['named', 'full'])
def test_refusal_precedes_staging_and_custody(
    client, basic_subscription, monkeypatch, tmp_path, phone, reason, status, scope
):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    from tests.unit.cloud_admission_enrollment import enroll_everyone_named, enroll_full
    from utils.observability import stt_cap_dispatch

    (enroll_everyone_named if scope == 'named' else enroll_full)(monkeypatch)
    metric = Mock()
    monkeypatch.setattr(stt_cap_dispatch, 'CLOUD_ADMISSION_REFUSALS', metric)
    resolve = Mock(return_value=TranscriptionAllowance('on_device', 0, reason))
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', resolve)
    begin, stage, archive = AsyncMock(), Mock(), Mock()
    monkeypatch.setattr(sync.custody_lease, 'begin_upload', begin)
    monkeypatch.setattr(sync, '_retrieve_file_paths_v2', stage)
    monkeypatch.setattr(sync, 'archive_mobile_batch_raw_files', archive)
    response = client.post(
        '/v2/sync-local-files',
        headers={} if phone is None else {'X-Omi-Phone-First': phone},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.status_code == status, response.text
    assert 'X-Omi-Rate-Limit-Reason' not in response.headers
    if status == 202:
        assert response.json() == {'status': 'kept_on_device', 'reason_code': 'keep_on_device'}
    elif status == 429:
        assert response.headers['Retry-After'] == '14400'
        assert response.json() == {
            'code': 'cloud_admission_refused',
            'detail': 'Transcription for this plan runs on the phone; local audio was not consumed',
        }
    else:
        assert int(response.headers['Retry-After']) > 0
        assert response.json() == {'code': 'allowance_unavailable'}
    if status != 503:
        metric.labels.assert_called_once_with(
            reason=reason, answer='kept_on_device' if status == 202 else '429', scope=scope
        )
    resolve.assert_called_once()
    begin.assert_not_called()
    stage.assert_not_called()
    archive.assert_not_called()
    sync.create_sync_job.assert_not_called()
    assert not (tmp_path / 'syncing').exists()


@pytest.mark.parametrize(
    'gate,single,first,reason,lock',
    [
        (None, True, False, 'plan_allowance_exhausted', True),
        ('false', True, False, 'allowance_unavailable', False),
        ('false', False, False, 'usage_invalid', False),
        ('false', False, False, 'plan_allowance_exhausted', True),
        ('false', False, True, 'plan_allowance_exhausted', False),
        ('true', False, False, 'plan_within_allowance', False),
    ],
)
def test_batch_handoff_preserves_lock_and_lookup_policy(
    client, basic_subscription, monkeypatch, gate, single, first, reason, lock
):
    if gate is None:
        monkeypatch.delenv('CLOUD_ADMISSION_GATE_ENABLED', raising=False)
    else:
        monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', gate)
        from tests.unit.cloud_admission_enrollment import enroll_everyone_named

        enroll_everyone_named(monkeypatch)
    wrapper = Mock(return_value=first)
    managed = reason == 'plan_within_allowance'
    resolve = Mock(
        return_value=TranscriptionAllowance('managed' if managed else 'on_device', 1 if managed else 0, reason)
    )
    accept = AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': 'batch'}))
    monkeypatch.setattr(sync, 'lever_enabled', lambda *args: single)
    monkeypatch.setattr(sync, 'has_transcription_credits', wrapper)
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', resolve)
    monkeypatch.setattr(sync, 'registered_record_response', AsyncMock(return_value=sync.RecordUploadRoute.BATCH))
    monkeypatch.setattr(sync, 'accept_batch_upload', accept)
    response = client.post(
        '/v2/sync-local-files',
        headers={'X-Omi-Phone-First': '1'},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.status_code == 202 and response.json() == {'job_id': 'batch'}
    assert accept.await_args.kwargs['should_lock'] is lock
    assert wrapper.call_count == int(gate != 'true' and not single)
    assert resolve.call_count == int(gate == 'true' or single or not first)


def test_enrolled_free_user_with_failed_receipt_is_refused_not_replayed(client, basic_subscription, monkeypatch):
    """The gate runs before the receipt lookup, so a FAILED earlier receipt never reaches an enrolled
    free user; the phone gets kept_on_device and stops looping on the old failure."""
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    from tests.unit.cloud_admission_enrollment import enroll_everyone_named

    enroll_everyone_named(monkeypatch)
    monkeypatch.setattr(
        sync,
        'resolve_transcription_allowance',
        Mock(return_value=TranscriptionAllowance('on_device', 0, 'plan_allowance_exhausted')),
    )
    ledger = Mock(return_value={'status': 'failed', 'engine': 'go'})
    monkeypatch.setattr(sync.legacy_dark, 'read_ledger_row', ledger)
    monkeypatch.setattr(sync, '_retrieve_file_paths_v2', Mock())
    response = client.post(
        '/v2/sync-local-files',
        headers={'X-Omi-Phone-First': '1'},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.status_code == 202 and response.json()['status'] == 'kept_on_device'
    ledger.assert_not_called()


def _answer(managed, reason):
    return TranscriptionAllowance('managed' if managed else 'on_device', 1 if managed else 0, reason)


@pytest.mark.parametrize(
    'header,plan,enforced,today,refused,lock',
    [
        # free + header + nothing left: refused before any custody call
        (
            '1',
            'basic',
            _answer(False, 'plan_allowance_exhausted'),
            _answer(False, 'plan_allowance_exhausted'),
            True,
            None,
        ),
        # no header: the path is today's, lock decision included
        (
            None,
            'basic',
            _answer(False, 'plan_allowance_exhausted'),
            _answer(False, 'plan_allowance_exhausted'),
            False,
            True,
        ),
        (None, 'basic', _answer(True, 'plan_within_allowance'), _answer(True, 'plan_within_allowance'), False, False),
        # paid over its limit, trial, support credit, BYOK, reviewer: enforced answer ignored, today's decides
        (
            '1',
            'unlimited',
            _answer(False, 'plan_allowance_exhausted'),
            _answer(False, 'plan_allowance_exhausted'),
            False,
            True,
        ),
        (
            '1',
            'unlimited',
            _answer(True, 'plan_within_allowance'),
            _answer(True, 'plan_within_allowance'),
            False,
            False,
        ),
        ('1', 'basic', _answer(True, 'support_credit'), _answer(False, 'plan_allowance_exhausted'), False, True),
        ('1', 'basic', _answer(True, 'byok'), _answer(True, 'byok'), False, False),
        # unknown plan or transient enforced answer: today's behaviour, never a new 503
        ('1', None, _answer(False, 'allowance_unavailable'), _answer(True, 'plan_within_allowance'), False, False),
        ('1', 'basic', _answer(False, 'allowance_unavailable'), _answer(False, 'allowance_unavailable'), False, False),
    ],
)
def test_percentage_user_is_refused_only_when_free_with_header(
    client, monkeypatch, header, plan, enforced, today, refused, lock
):
    from tests.unit.cloud_admission_enrollment import enroll_percent

    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    enroll_percent(monkeypatch, 100)

    def resolve(uid, *args, enforce=None, **kwargs):
        return enforced if enforce is True else today

    seen = Mock(side_effect=resolve)
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', seen)
    subscription = None if plan is None else SimpleNamespace(plan=plan)
    monkeypatch.setattr(sync.users_db, 'get_user_valid_subscription', Mock(return_value=subscription))
    monkeypatch.setattr(sync.users_db, 'is_byok_active', Mock(return_value=False))
    monkeypatch.setattr(sync, 'lever_enabled', lambda *args: True)
    begin = AsyncMock()
    stage = Mock(wraps=sync._retrieve_file_paths_v2)
    monkeypatch.setattr(sync.custody_lease, 'begin_upload', begin)
    monkeypatch.setattr(sync, '_retrieve_file_paths_v2', stage)
    accept = AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': 'batch'}))
    monkeypatch.setattr(sync, 'registered_record_response', AsyncMock(return_value=sync.RecordUploadRoute.BATCH))
    monkeypatch.setattr(sync, 'accept_batch_upload', accept)
    response = client.post(
        '/v2/sync-local-files',
        headers={} if header is None else {'X-Omi-Phone-First': header},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.status_code == 202
    if refused:
        assert response.json() == {'status': 'kept_on_device', 'reason_code': 'keep_on_device'}
        begin.assert_not_called()
        stage.assert_not_called()
        accept.assert_not_called()
    else:
        assert response.json() == {'job_id': 'batch'}
        assert accept.await_args.kwargs['should_lock'] is lock
        if header is None:
            assert all('enforce' not in call.kwargs for call in seen.call_args_list)  # exactly today's call


@pytest.mark.parametrize('request_keys,active', [(True, False), (False, True)])
def test_percentage_user_with_byok_keeps_todays_answer(monkeypatch, request_keys, active):
    """Real helper, real resolver module: a basic percentage user with BYOK is never enforced."""
    monkeypatch.setattr(sync.users_db, 'get_user_valid_subscription', Mock(return_value=SimpleNamespace(plan='basic')))
    monkeypatch.setattr(sync.users_db, 'is_byok_active', Mock(return_value=active))
    resolver = Mock(side_effect=AssertionError('enforced resolver must not run'))
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', resolver)
    assert sync._enrolled_upload_allowance('u', 'percent', request_keys) is None
    resolver.assert_not_called()


@pytest.mark.parametrize('scope', ['named', 'percent'])
@pytest.mark.parametrize('refused', [True, False])
def test_a_gated_upload_never_reaches_go_batch_admission(client, monkeypatch, scope, refused):
    """The account is pinned to Go. The refusal answers before the pin is even read; the same upload,
    funded, is handed to Go, so the test cannot pass because the Go path was unreachable."""
    from tests.unit.cloud_admission_enrollment import enroll_everyone_named, enroll_percent
    from utils.batch_pipeline import go_session
    from database.batch_engine_pin import EnginePin

    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    enroll_everyone_named(monkeypatch) if scope == 'named' else enroll_percent(monkeypatch, 100)
    answer = _answer(False, 'plan_allowance_exhausted') if refused else _answer(True, 'support_credit')
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', Mock(return_value=answer))
    monkeypatch.setattr(sync.users_db, 'get_user_valid_subscription', Mock(return_value=SimpleNamespace(plan='basic')))
    monkeypatch.setattr(sync.users_db, 'is_byok_active', Mock(return_value=False))
    monkeypatch.setattr(sync, 'lever_enabled', lambda *args: True)
    monkeypatch.setattr(sync, 'byok_held_on_python', lambda *args: False)
    monkeypatch.setattr(sync, 'session_log_configured', lambda: True)
    pin = AsyncMock(return_value=EnginePin('go', 1))
    accept = AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': 'go'}))
    wire = Mock(side_effect=AssertionError('no request may leave for workerd'))
    monkeypatch.setattr(sync.go_session_intake, 'admission_pin', pin)
    monkeypatch.setattr(sync, 'accept_batch_upload', accept)
    monkeypatch.setattr(go_session, '_call', wire)
    response = client.post(
        '/v2/sync-local-files',
        headers={'X-Omi-Phone-First': '1'},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.status_code == 202, response.text
    if refused:
        assert response.json() == {'status': 'kept_on_device', 'reason_code': 'keep_on_device'}
        pin.assert_not_called()
        accept.assert_not_called()
    else:
        assert response.json() == {'job_id': 'go'}
        pin.assert_awaited_once()
        assert accept.await_args.kwargs['routing_pin'].engine == 'go'
    wire.assert_not_called()


@pytest.mark.parametrize('scope', ['percent', 'full'])
def test_user_inside_the_pairing_window_is_funded_and_unlocked(client, monkeypatch, scope):
    """The gate's window answer is the edge's decision: Go is told funded, and nothing is locked."""
    from tests.unit.cloud_admission_enrollment import enroll_full, enroll_percent

    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    (enroll_full if scope == 'full' else enroll_percent)(monkeypatch, 100)
    resolve = Mock(return_value=TranscriptionAllowance('managed', None, 'first_pairing_window', limit_seconds=18000))
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', resolve)
    monkeypatch.setattr(sync.users_db, 'get_user_valid_subscription', Mock(return_value=SimpleNamespace(plan='basic')))
    monkeypatch.setattr(sync.users_db, 'is_byok_active', Mock(return_value=False))
    accept = AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': 'batch'}))
    monkeypatch.setattr(sync, 'registered_record_response', AsyncMock(return_value=sync.RecordUploadRoute.BATCH))
    monkeypatch.setattr(sync, 'accept_batch_upload', accept)
    response = client.post(
        '/v2/sync-local-files',
        headers={'X-Omi-Phone-First': '1'},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.json() == {'job_id': 'batch'}
    assert accept.await_args.kwargs['should_lock'] is False
    assert accept.await_args.kwargs['allowance_claim']()[0] == 'funded'
    resolve.assert_called_once()


@pytest.mark.parametrize('phone,header', [('1', 'present'), (None, 'absent'), ('0', 'absent')])
@pytest.mark.parametrize(
    'limit,single,plan',
    [
        (18000, True, 'basic'),
        (None, True, 'other'),
        (90000, True, 'other'),
        (0, True, 'unknown'),
        (18000, False, 'unknown'),
    ],
)
def test_phone_first_adoption_is_counted_with_the_gate_off(client, monkeypatch, phone, header, limit, single, plan):
    """One count per upload from the allowance today's path already resolved: no lookup is added."""
    from prometheus_client import REGISTRY

    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'false')
    resolve = Mock(return_value=TranscriptionAllowance('managed', 5, 'plan_within_allowance', limit_seconds=limit))
    wrapper = Mock(return_value=True)
    subscription_read = Mock(side_effect=AssertionError('telemetry must not read the plan'))
    monkeypatch.setattr(sync, 'lever_enabled', lambda *args: single)
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', resolve)
    monkeypatch.setattr(sync, 'has_transcription_credits', wrapper)
    monkeypatch.setattr(sync.users_db, 'get_user_valid_subscription', subscription_read)
    monkeypatch.setattr(sync, 'registered_record_response', AsyncMock(return_value=sync.RecordUploadRoute.BATCH))
    monkeypatch.setattr(
        sync, 'accept_batch_upload', AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': 'batch'}))
    )
    labels = {'plan': plan, 'header': header}

    def count():
        return REGISTRY.get_sample_value('omi_sync_phone_first_uploads_total', labels) or 0

    before = count()
    response = client.post(
        '/v2/sync-local-files',
        headers={} if phone is None else {'X-Omi-Phone-First': phone},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.status_code == 202
    assert count() == before + 1
    assert (resolve.call_count, wrapper.call_count) == ((1, 0) if single else (0, 1))


def _off_loop(answer, seen):
    """A rule read that fails the request if it runs on the event loop, where a flag refresh would block."""
    import asyncio

    def read(*args):
        with pytest.raises(RuntimeError, match='no running event loop'):
            asyncio.get_running_loop()
        seen.append(args)
        return answer

    return read


def test_the_upload_scope_is_read_off_the_event_loop(client, basic_subscription, monkeypatch):
    seen = []
    monkeypatch.setattr(sync, 'cloud_admission_upload_scope', _off_loop('named', seen))
    monkeypatch.setattr(
        sync, 'resolve_transcription_allowance', Mock(return_value=_answer(False, 'plan_allowance_exhausted'))
    )
    response = client.post(
        '/v2/sync-local-files',
        headers={'X-Omi-Phone-First': '1'},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.json()['status'] == 'kept_on_device'
    assert seen == [('synthetic-uid', True)]


@pytest.mark.parametrize('scope', ['named', 'full', None])
async def test_the_listen_rule_is_read_off_the_event_loop(monkeypatch, scope):
    from utils import listen_session_bootstrap as bootstrap

    seen = []
    record = Mock()
    monkeypatch.setattr(bootstrap, 'record_cloud_admission_refusal', record)
    monkeypatch.setattr(bootstrap, 'cloud_admission_upload_scope', _off_loop(scope, seen))
    refused = _answer(False, 'plan_allowance_exhausted')
    monkeypatch.setattr(bootstrap, 'resolve_transcription_allowance', lambda uid, source=None: refused)
    monkeypatch.setattr(bootstrap.user_db, 'is_exists_user', lambda uid: True)
    monkeypatch.setattr(bootstrap, 'get_user_transcription_preferences', lambda uid: {})
    monkeypatch.setattr(bootstrap, 'FAIR_USE_ENABLED', False)
    base = await bootstrap.load_listen_connect_base('uid', source='omi', use_custom_stt=False)
    assert base.user_has_credits is False
    assert seen == [('uid', False)]
    if scope is None:
        record.assert_not_called()
    else:
        record.assert_called_once_with('unknown', 'listen_refused', scope)


@pytest.mark.parametrize('plan,status', [('plus', 'active'), ('unlimited', 'active'), ('unlimited', 'trialing')])
def test_full_skips_free_gate_for_paid_and_trial_users(monkeypatch, plan, status):
    subscription = SimpleNamespace(plan=plan, status=status)
    monkeypatch.setattr(sync.users_db, 'get_user_valid_subscription', Mock(return_value=subscription))
    resolve = Mock()
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', resolve)
    assert sync._enrolled_upload_allowance('u', 'full') is None
    resolve.assert_not_called()


def test_batch_fallback_checks_completed_record_alias(client, monkeypatch):
    archive = Mock(return_value=[])
    monkeypatch.setattr(sync, 'archive_mobile_batch_raw_files', archive)
    monkeypatch.setattr(sync, 'registered_record_response', AsyncMock(return_value=sync.RecordUploadRoute.BATCH))
    monkeypatch.setattr(sync, 'accept_batch_upload', AsyncMock(return_value=JSONResponse(status_code=202, content={})))
    response = client.post(
        '/v2/sync-local-files',
        params={'conversation_id': 'source'},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.status_code == 202
    uid, _, metadata = archive.call_args.args
    assert metadata['_archive_hint'] == 'source'
    canonical = archive_followup.record_identity(uid, 'source')[0]
    alias = {'record_content_id': canonical, 'job_id': 'job', 'status': 'completed'}
    result = {'total_segments': 1, 'failed_segments': 0, 'errors': [], 'outcome': 'expected_silence'}
    ledger = {'job_id': 'job', 'status': 'completed', 'result': result, 'archive_cut': False}

    def lookup(client, owner, key):
        assert owner == uid
        doc = Mock()
        doc.get.return_value.to_dict.return_value = {metadata['_archive_content']: alias, canonical: ledger}[key]
        return doc

    monkeypatch.setattr(archive_followup, 'sync_content_document', lookup)
    bucket = Mock()
    blob = bucket.blob.return_value
    blob.name = f'raw-sync/{uid}/synthetic'
    blob.time_created = datetime(2026, 12, 26, tzinfo=timezone.utc)
    row = Mock()
    row.to_dict.return_value = {
        'owner': uid,
        'hint': metadata['_archive_hint'],
        'content': metadata['_archive_content'],
        'state': 'waiting',
        'since': 1,
        'paths': [blob.name],
    }
    archive_followup.deliver(Mock(), bucket, row)
    patch = row.reference.update.call_args.args[0]
    assert patch['state'] == 'ready' and patch['empty'] and patch['ids'] == []


@pytest.fixture(
    params=[
        pytest.param((60, {}, True), id='heavy-mid-month'),
        pytest.param((86340, {}, True), id='last-minute'),
        pytest.param((None, {}, True), id='missing-end'),
        pytest.param((86400, {}, False), id='expired'),
        pytest.param((60, {'cancel_at_period_end': True}, False), id='scheduled-cancel'),
        pytest.param((60, {'status': 'inactive'}, False), id='inactive'),
    ]
)
def renewal(request, monkeypatch):
    from models.users import Subscription
    from utils import subscription as sub

    late, fields, admitted = request.param
    end = None if late is None else int(datetime.now(timezone.utc).timestamp()) - late
    stored = Subscription(plan='unlimited', current_period_end=end, **fields)
    db = Mock()
    snapshot = db.collection.return_value.document.return_value.get.return_value
    snapshot.to_dict.return_value = {'subscription': stored.model_dump()}
    monkeypatch.setattr(sync.users_db, 'db', db)
    monkeypatch.setattr(sync.users_db, 'user_snapshot', Mock(return_value=snapshot))
    monkeypatch.setattr(sync.users_db, 'lever_enabled', lambda *args: False)
    monkeypatch.setattr(sync.users_db, 'is_byok_active', Mock(return_value=False))
    monkeypatch.setattr(sub.cloud_admission_grace, 'read_funding', Mock(return_value=(None, None, 1)))
    monkeypatch.setattr(sub.credits, 'enabled', lambda: False)
    usage = Mock(return_value={'transcription_seconds': 180000})
    monkeypatch.setattr(sub, 'get_monthly_usage_for_subscription', usage)
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    yield admitted
    usage.assert_not_called()


def test_listen_and_batch_renewal(monkeypatch, renewal):
    from tests.unit.cloud_admission_enrollment import enroll_full
    from utils import stt_cap_dispatch, subscription as sub

    enroll_full(monkeypatch)
    monkeypatch.setattr(stt_cap_dispatch, 'offline_admission_enabled', lambda *args: True)
    expected = 'paid_renewal_grace' if renewal else 'plan_allowance_exhausted'
    assert sub.has_transcription_credits('renewal') is renewal
    assert sub.resolve_transcription_allowance('renewal').reason == expected
    assert stt_cap_dispatch.funded_allowance('renewal', lane='batch', ready_usage_only=True).reason == expected


@pytest.mark.parametrize('scope', ['named', 'percent', 'full'])
def test_sync_renewal_batch_handoff(client, monkeypatch, scope, renewal):
    from tests.unit.cloud_admission_enrollment import enroll_everyone_named, enroll_full, enroll_percent
    from utils import subscription as sub

    if scope == 'named':
        enroll_everyone_named(monkeypatch)
    else:
        (enroll_full if scope == 'full' else enroll_percent)(monkeypatch, 100)
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', sub.resolve_transcription_allowance)
    accept = AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': 'batch'}))
    monkeypatch.setattr(sync, 'registered_record_response', AsyncMock(return_value=sync.RecordUploadRoute.BATCH))
    monkeypatch.setattr(sync, 'accept_batch_upload', accept)
    response = client.post(
        '/v2/sync-local-files',
        headers={'X-Omi-Phone-First': '1'},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    if not renewal:
        assert response.json() == {'status': 'kept_on_device', 'reason_code': 'keep_on_device'}
        accept.assert_not_awaited()
        return
    assert response.json() == {'job_id': 'batch'}
    assert accept.await_args.kwargs['should_lock'] is False
    assert accept.await_args.kwargs['allowance_claim']()[0] == 'funded'


@pytest.mark.parametrize('scope', ['percent', 'full'])
def test_stored_subscription_error_retries_before_custody(client, monkeypatch, scope):
    monkeypatch.setattr(sync, 'cloud_admission_upload_scope', lambda *args: scope)
    monkeypatch.setattr(sync.users_db, 'get_user_valid_subscription', Mock(side_effect=TimeoutError))
    response = client.post(
        '/v2/sync-local-files',
        headers={'X-Omi-Phone-First': '1'},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.status_code == 503
    assert response.json() == {'code': 'allowance_unavailable'}
    assert response.headers['Retry-After'] == '60'
