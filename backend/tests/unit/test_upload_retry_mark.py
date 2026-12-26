"""Every temporary 503 on the phone upload routes, and whether released phones keep retrying it (SCA-10562)."""

import json
import time

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from google.api_core.exceptions import Aborted
from prometheus_client import REGISTRY

from database.legal_holds import DestructiveOperationInProgress
from routers import sync
from tests.unit.test_sync_poll_limit import poll_client, poll_lua, poll_redis  # noqa: F401
from utils.batch_pipeline import go_session, go_session_intake, live_upload
from utils.batch_pipeline.intake_support import sync_unavailable_response
from utils.multipart import MultipartMaxPartSizeRoute, max_part_size
from utils.other.account_gate_app import register_account_gate_handlers
from utils.sync import capture_manifest, record_token_lease
from utils.sync import upload_response_attribution as attribution, upload_retry_mark as mark
from utils.sync.admission_responses import privacy_blocked_response, sync_finalization_retrying

SYNC, SPARSE = '/v2/sync-local-files', '/v2/capture-receipts/upload'
DEVICE = 'android_abcdef01'


def _json(code, retry_after, status=503, **headers):
    return JSONResponse(status_code=status, headers={'Retry-After': retry_after, **headers}, content={'code': code})


def _phone_keeps_retrying(response) -> bool:
    """The released app's rule: SyncUploadHttpException.server and isSyncUploadRateLimitResponse."""
    return (
        response.status_code == 503
        and response.json().get('code') == 'record_capture_pending'
        and response.headers.get(mark.HEADER) == 'missing-jobs-v1'
        and 'X-Omi-Rate-Limit-Reason' not in response.headers
    )


def _marks(method, outcome):
    return sum(
        sample.value
        for metric in REGISTRY.collect()
        for sample in metric.samples
        if sample.name == 'omi_sync_upload_retry_mark_total'
        and (sample.labels['method'], sample.labels['outcome']) == (method, outcome)
    )


def _post(answer, path=SYNC, dependencies=(), names=(), headers=None):
    @max_part_size(1024)
    async def endpoint(request: Request):
        if isinstance(answer, Exception):
            raise answer
        return answer

    app = FastAPI()
    register_account_gate_handlers(app)
    router = APIRouter(route_class=MultipartMaxPartSizeRoute)
    router.add_api_route(path, endpoint, methods=['POST'], dependencies=list(dependencies))
    app.include_router(router)
    files = [('files', (name, b'audio')) for name in names]
    return TestClient(app, raise_server_exceptions=False).post(path, files=files or None, headers=headers)


RECORDING_WAITS = [
    *(
        pytest.param(lambda reason=reason: live_upload._pending(reason), id=reason.value)
        for reason in live_upload.RecordUploadWait
    ),
    pytest.param(
        lambda: live_upload._pending(live_upload.RecordUploadWait.RECORD_JOBS_MISSING, waiting_for_jobs=True),
        id='waiting_for_jobs',
    ),
    pytest.param(lambda: _json('record_capture_pending', '30'), id='record_router_missing'),
]

# Account-wide or service-wide. The typed form would switch off the phone's account pause.
ACCOUNT_REFUSALS = [
    pytest.param(
        lambda: _json('backfill_capacity', '40000', **{'X-Omi-Rate-Limit-Reason': 'backfill_capacity'}),
        'backfill_capacity',
        '40000',
        id='backfill_day_cap',
    ),
    pytest.param(
        lambda: _json('backfill_capacity', '3600', **{'X-Omi-Rate-Limit-Reason': 'backfill_capacity'}),
        'backfill_capacity',
        '3600',
        id='backfill_paused',
    ),
    pytest.param(lambda: _json('sync_ledger_fence_cutover', '60'), 'sync_ledger_fence_cutover', '60', id='cutover'),
    pytest.param(lambda: _json('allowance_unavailable', '60'), 'allowance_unavailable', '60', id='allowance'),
    pytest.param(sync_unavailable_response, 'sync_batch_unavailable', '30', id='intake_and_go_session'),
    pytest.param(lambda: _json('sync_batch_unavailable', '1'), 'sync_batch_unavailable', '1', id='coalescing_wait'),
    pytest.param(
        lambda: _json('capture_clock_identity_required', '30'), 'capture_clock_identity_required', '30', id='clock'
    ),
    pytest.param(
        lambda: record_token_lease._custody_503('Retain local audio', 'custody_begin_unavailable'),
        None,
        '30',
        id='custody_admission',
    ),
    pytest.param(sync_finalization_retrying, None, '10', id='finalization'),
    pytest.param(
        lambda: HTTPException(503, 'Historical recovery is paused', headers={'Retry-After': '30'}),
        None,
        '30',
        id='retained_recovery_paused',
    ),
    pytest.param(lambda: HTTPException(503, 'Rate limiter unavailable'), None, '30', id='rate_limiter'),
]


@pytest.mark.parametrize('path', [SYNC, SPARSE])
@pytest.mark.parametrize('switch', ['on', 'off'])
@pytest.mark.parametrize('answer', RECORDING_WAITS)
def test_recording_waits_reach_phones_as_temporary(answer, switch, path, monkeypatch):
    monkeypatch.setenv(mark.SWITCH, switch)
    original = answer()
    body, pace = json.loads(original.body), original.headers['Retry-After']
    # The switch must leave the answer that already carried the header alone.
    expected = switch == 'on' or mark.HEADER in original.headers
    outcome = 'marked' if expected else 'plain'
    before = _marks('POST', outcome)
    response = _post(original, path)
    assert _phone_keeps_retrying(response) is expected
    assert response.json() == body and response.headers['Retry-After'] == pace
    assert _marks('POST', outcome) == before + 1


@pytest.mark.parametrize('switch', ['on', 'off'])
@pytest.mark.parametrize('answer,code,pace', ACCOUNT_REFUSALS)
def test_account_refusals_keep_their_account_pause(answer, code, pace, switch, monkeypatch):
    monkeypatch.setenv(mark.SWITCH, switch)
    before = _marks('POST', 'plain')
    response = _post(answer())
    assert response.status_code == 503 and response.json().get('code') == code
    assert response.headers['Retry-After'] == pace and mark.HEADER not in response.headers
    assert _marks('POST', 'plain') == before + 1


def test_dependency_503_is_plain():
    def refuse():
        raise HTTPException(503, {'code': 'record_capture_pending'})

    response = _post(JSONResponse({}), dependencies=[Depends(refuse)])
    assert response.status_code == 503 and mark.HEADER not in response.headers


@pytest.mark.parametrize(
    'answer',
    [
        privacy_blocked_response,
        lambda: _json('record_capture_privacy_blocked', '1', 409),
        lambda: _json('record_capture_byok_conflict', '1', 409),
        lambda: _json('record_capture_conflict', '1', 409),
        lambda: _json('record_capture_pending', '1', 409),
    ],
)
def test_permanent_answers_are_never_marked(answer):
    before = _marks('POST', 'marked'), _marks('POST', 'plain')
    response = _post(answer())
    assert response.status_code == 409 and mark.HEADER not in response.headers
    assert (_marks('POST', 'marked'), _marks('POST', 'plain')) == before


HOUR = 3600
IOS, ANDROID = ({'X-App-Platform': p, 'X-App-Build': b} for p, b in (('ios', '1898'), ('android', '1901')))


def _aged(hours):
    return f'audio_omi_{int(time.time() - hours * HOUR)}.bin'


def _go(branch):
    """Refusals that go_session_intake and routers/sync.py build by name."""
    return pytest.param(lambda: sync_unavailable_response(branch), branch, id=branch)


# Python answers these for accounts that Go owns, or while Go intake is paused.
GO_REFUSALS = [
    pytest.param(
        lambda: go_session_intake.pin_unavailable_response(go_session_intake.GoIntakePaused()),
        'go_intake_paused',
        id='go_intake_paused',
    ),
    pytest.param(
        lambda: go_session_intake.pin_unavailable_response(go_session.GoEpochDraining()),
        'go_epoch_draining',
        id='go_epoch_draining',
    ),
    pytest.param(
        lambda: go_session_intake.pin_unavailable_response(go_session_intake.GoReceiptPagePending()),
        'go_receipt_page',
        id='go_receipt_page',
    ),
    pytest.param(
        lambda: go_session_intake.pin_unavailable_response(RuntimeError(), handback=True),
        'go_handback_unavailable',
        id='go_handback_unavailable',
    ),
    pytest.param(
        lambda: go_session_intake.pin_unavailable_response(RuntimeError()),
        'go_pin_unavailable',
        id='go_pin_unavailable',
    ),
    pytest.param(
        lambda: go_session_intake.record_refusal('batch_live_v1', 'go_record_target'),
        'go_record_target',
        id='go_record_target',
    ),
    pytest.param(sync_unavailable_response, 'intake_error', id='intake_error'),
    _go('go_cohort_closed'),
    _go('go_session_closed'),
    _go('go_status_missing'),
    _go('go_record_snapshot'),
    _go('go_unsupported_target'),
    _go('go_content_missing'),
    _go('go_submit_not_sent'),
    _go('go_receipt_unfinished'),
    _go('go_router_ineligible'),
    _go('go_intake_ineligible'),
    _go('go_byok'),
    _go('go_missing_target'),
    _go('go_pin_changed'),
    _go('go_v3_closed'),
    _go('python_intake_refused'),
    _go('repaired_clock_batch_declined'),
]


def _assert_daily_retry_form(response, retry_after):
    assert _phone_keeps_retrying(response)
    assert response.headers['Retry-After'] == retry_after
    body = response.json()
    assert set(body) == {'code', 'detail', 'retry_after_seconds'} and isinstance(body['detail'], str)
    assert body['retry_after_seconds'] == max(int(retry_after), HOUR)


@pytest.mark.parametrize('path', [SYNC, SPARSE])
@pytest.mark.parametrize('client', [IOS, ANDROID], ids=['ios', 'android'])
@pytest.mark.parametrize('answer,code,pace', ACCOUNT_REFUSALS)
def test_affected_build_keeps_retrying_an_old_file(answer, code, pace, client, path):
    before = _marks('POST', 'converted')
    _assert_daily_retry_form(_post(answer(), path, names=[_aged(71)], headers=client), pace)
    assert _marks('POST', 'converted') == before + 1


@pytest.mark.parametrize('client', [IOS, ANDROID], ids=['ios', 'android'])
@pytest.mark.parametrize('answer,branch', GO_REFUSALS)
def test_go_refusals_sent_by_python_are_converted(answer, branch, client):
    labels = {
        'route': SYNC,
        'status': '503',
        'reason': 'sync_batch_unavailable',
        'branch': branch,
        'memo': '-',
    }
    before = REGISTRY.get_sample_value('omi_sync_upload_responses_total', labels) or 0
    _assert_daily_retry_form(_post(answer(), names=[_aged(71)], headers=client), '30')
    # The response counter still names the original refusal.
    assert REGISTRY.get_sample_value('omi_sync_upload_responses_total', labels) == before + 1


def test_every_named_go_refusal_has_a_case():
    named = {branch for branch in attribution._LOG_BRANCHES if branch.startswith('go_')}
    assert named <= {case.values[1] for case in GO_REFUSALS}


def test_first_refusal_of_an_old_file_waits_an_hour():
    """Its 72 hours start now, so the phone uses the ordinary backoff: the longer of body and header."""
    response = _post(sync_unavailable_response(), names=[_aged(100)], headers=IOS)
    wait = max(response.json()['retry_after_seconds'], int(response.headers['Retry-After']))
    assert _phone_keeps_retrying(response) and wait >= HOUR


@pytest.mark.parametrize(
    'headers',
    [
        {},
        {'X-App-Platform': 'ios'},
        {'X-App-Build': '1898'},
        {'X-App-Platform': 'ios', 'X-App-Build': '1897'},
        {'X-App-Platform': 'android', 'X-App-Build': '1898'},
        {'X-App-Platform': 'android', 'X-App-Build': '1900'},
        {'X-App-Platform': 'macos', 'X-App-Build': '1901'},
        {'X-App-Platform': 'ios', 'X-App-Build': '1.0.619+1898'},
        {'X-App-Platform': 'ios', 'X-App-Build': '-1898'},
        {'X-App-Platform': 'ios', 'X-App-Build': '9' * 5000},
    ],
)
def test_other_and_unknown_builds_keep_the_original_answer(headers):
    response = _post(sync_unavailable_response(), names=[_aged(100)], headers=headers)
    assert response.json()['code'] == 'sync_batch_unavailable' and mark.HEADER not in response.headers


@pytest.mark.parametrize('platform,build', [('ios', '1910'), ('android', '1910')])
def test_later_builds_without_the_app_fix_are_affected(platform, build, monkeypatch):
    headers = {'X-App-Platform': platform, 'X-App-Build': build}
    assert _phone_keeps_retrying(_post(sync_unavailable_response(), names=[_aged(71)], headers=headers))
    monkeypatch.setitem(mark.AFFECTED_BUILDS, platform, (1898, 1909))
    assert not _phone_keeps_retrying(_post(sync_unavailable_response(), names=[_aged(71)], headers=headers))


@pytest.mark.parametrize(
    'names,converted',
    [
        pytest.param([0.1], False, id='fresh'),
        pytest.param([70], False, id='under_limit'),
        pytest.param([0.1, 71], True, id='mixed'),
        pytest.param([-1], True, id='future_clock'),
        pytest.param(['a_1e1000005.bin'], True, id='overflowing_time'),
        pytest.param(['audio_253402300800000.bin'], True, id='outside_datetime_range'),
        pytest.param(['audio_1e9999999999.bin'], True, id='large_exponent'),
        pytest.param([], True, id='no_names'),
    ],
)
def test_only_a_file_that_could_be_stopped_is_converted(names, converted):
    names = [name if isinstance(name, str) else _aged(name) for name in names]
    outcome = 'converted' if converted else 'recent'
    before = _marks('POST', outcome)
    response = _post(sync_unavailable_response(), names=names, headers=IOS)
    assert _phone_keeps_retrying(response) is converted
    assert response.json()['code'] == ('record_capture_pending' if converted else 'sync_batch_unavailable')
    assert _marks('POST', outcome) == before + 1


def test_switch_off_restores_the_original_answer(monkeypatch):
    monkeypatch.setenv(mark.SWITCH, 'off')
    response = _post(sync_unavailable_response(), names=[_aged(100)], headers=IOS)
    assert response.json()['code'] == 'sync_batch_unavailable' and mark.HEADER not in response.headers


@pytest.mark.parametrize('error', [DestructiveOperationInProgress('held'), Aborted('contention')])
def test_app_level_busy_answers_are_converted(error):
    """These are built after the route wrapper has exited."""
    response = _post(error, names=[_aged(71)], headers=IOS)
    _assert_daily_retry_form(response, response.headers['Retry-After'])
    assert not _phone_keeps_retrying(_post(error, names=[_aged(1)], headers=IOS))


@pytest.mark.parametrize('code', ['record_capture_privacy_blocked', 'record_capture_conflict'])
def test_permanent_answers_to_an_affected_build_are_unchanged(code):
    response = _post(_json(code, '1', 409), names=[_aged(100)], headers=IOS)
    assert response.status_code == 409 and response.json() == {'code': code}
    assert mark.HEADER not in response.headers


def test_both_upload_routes_use_the_wrapper():
    routes = [route for route in sync.router.routes if route.path in (SYNC, SPARSE) and 'POST' in route.methods]
    assert {route.path for route in routes} == {SYNC, SPARSE}
    assert all(isinstance(route, MultipartMaxPartSizeRoute) for route in routes)


@pytest.mark.parametrize('wait', ['reservation_pending', 'record_jobs_missing', 'coverage'])
@pytest.mark.parametrize(
    'name,switch,status',
    [
        pytest.param(lambda now: f'audio_omi_{now - 60}.bin', 'on', 503, id='recent'),
        pytest.param(lambda now: f'audio_omi_{now - 70 * HOUR}.bin', 'on', 503, id='under_limit'),
        pytest.param(lambda now: f'audio_omi_{now - 71 * HOUR}.bin', 'on', 204, id='old'),
        pytest.param(lambda now: f'audio_omi_{now - 71 * HOUR}.bin', 'off', 503, id='old_switch_off'),
        pytest.param(lambda now: f'audio_omi_{now + HOUR}.bin', 'on', 204, id='future_clock'),
        pytest.param(lambda now: 'untimed.bin', 'on', 204, id='no_time'),
        pytest.param(lambda now: 'a_1e1000005.bin', 'on', 204, id='overflowing_time'),
    ],
)
def test_probe_never_holds_a_file_the_phone_would_stop(  # noqa: F811
    poll_client, monkeypatch, name, switch, status, wait
):
    monkeypatch.setenv(mark.SWITCH, switch)
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    now = int(time.time())
    claims = [{'name': name(now), 'sha256': 'a' * 64}]
    headers = {'X-App-Platform': 'android', 'X-Device-Id-Hash': 'abcdef01'}
    if wait == 'coverage':
        monkeypatch.setattr(sync, 'coverage_precheck_enabled', lambda _: True)
        monkeypatch.setattr(sync, 'coverage_wait_memo_enabled', lambda: True)
        monkeypatch.setattr(sync, 'verify_coverage_ticket', lambda *_: ('key', 1, now + 900))
        monkeypatch.setattr(sync, 'cached_coverage_wait', lambda _: True)
        headers['X-Omi-Wal-Coverage'] = 'ticket'
    else:
        monkeypatch.setattr(live_upload, 'cached_record_wait', lambda *_: wait)
        monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff_enabled', lambda: False)
        monkeypatch.setattr(live_upload.record_wal_handoff.receipts, 'has_receipts', lambda *_: False)
        headers['X-Omi-Wal-Retry'] = capture_manifest.issue_retry_handle('owner', DEVICE, 'target', claims)
    before = _marks('PUT', 'probe_to_upload')
    response = poll_client.put(SYNC, json={'conversation_id': 'target', 'files': claims}, headers=headers)
    # A stale missing-job hint also allows upload, independently of the age override.
    assert response.status_code == (204 if wait == 'record_jobs_missing' else status), response.text
    assert _marks('PUT', 'probe_to_upload') == before + (status == 204)
