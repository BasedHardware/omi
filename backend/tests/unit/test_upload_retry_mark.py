"""Every temporary 503 on the phone upload routes, and whether released phones keep retrying it (SCA-10562)."""

import json
import time

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from routers import sync
from tests.unit.test_sync_poll_limit import poll_client, poll_lua, poll_redis  # noqa: F401
from utils.batch_pipeline import live_upload
from utils.batch_pipeline.intake_support import sync_unavailable_response
from utils.multipart import MultipartMaxPartSizeRoute
from utils.sync import capture_manifest, record_token_lease, upload_retry_mark as mark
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
    labels = {'method': method, 'outcome': outcome}
    return REGISTRY.get_sample_value('omi_sync_upload_retry_mark_total', labels) or 0.0


def _post(answer, path=SYNC, dependencies=()):
    async def endpoint():
        if isinstance(answer, Exception):
            raise answer
        return answer

    app = FastAPI()
    router = APIRouter(route_class=MultipartMaxPartSizeRoute)
    router.add_api_route(path, endpoint, methods=['POST'], dependencies=list(dependencies))
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False).post(path)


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


@pytest.mark.parametrize('ticketed', [False, True])
@pytest.mark.parametrize(
    'name,switch,status',
    [
        pytest.param(lambda now: f'audio_omi_{now - 60}.bin', 'on', 503, id='recent'),
        pytest.param(lambda now: f'audio_omi_{now - 70 * HOUR}.bin', 'on', 503, id='under_limit'),
        pytest.param(lambda now: f'audio_omi_{now - 71 * HOUR}.bin', 'on', 204, id='old'),
        pytest.param(lambda now: f'audio_omi_{now - 71 * HOUR}.bin', 'off', 503, id='old_switch_off'),
        pytest.param(lambda now: f'audio_omi_{now + HOUR}.bin', 'on', 204, id='future_clock'),
        pytest.param(lambda now: 'untimed.bin', 'on', 204, id='no_time'),
    ],
)
def test_probe_never_holds_a_file_the_phone_would_stop(  # noqa: F811
    poll_client, monkeypatch, name, switch, status, ticketed
):
    monkeypatch.setenv(mark.SWITCH, switch)
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'synthetic-test-key')
    now = int(time.time())
    claims = [{'name': name(now), 'sha256': 'a' * 64}]
    headers = {'X-App-Platform': 'android', 'X-Device-Id-Hash': 'abcdef01'}
    if ticketed:
        monkeypatch.setattr(sync, 'coverage_precheck_enabled', lambda _: True)
        monkeypatch.setattr(sync, 'coverage_wait_memo_enabled', lambda: True)
        monkeypatch.setattr(sync, 'verify_coverage_ticket', lambda *_: ('key', 1, now + 900))
        monkeypatch.setattr(sync, 'cached_coverage_wait', lambda _: True)
        headers['X-Omi-Wal-Coverage'] = 'ticket'
    else:
        monkeypatch.setattr(live_upload, 'cached_record_wait', lambda *_: 'record_jobs_missing')
        monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff_enabled', lambda: False)
        monkeypatch.setattr(live_upload.record_wal_handoff.receipts, 'has_receipts', lambda *_: False)
        headers['X-Omi-Wal-Retry'] = capture_manifest.issue_retry_handle('owner', DEVICE, 'target', claims)
    before = _marks('PUT', 'probe_to_upload')
    response = poll_client.put(SYNC, json={'conversation_id': 'target', 'files': claims}, headers=headers)
    assert response.status_code == status, response.text
    assert _marks('PUT', 'probe_to_upload') == before + (status == 204)
