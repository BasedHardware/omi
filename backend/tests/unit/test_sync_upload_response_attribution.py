"""SCA-3376 PR-0: every final POST answer on the sync upload routes is counted once, by bounded reason.

Pins: one count per request (returned, raised, multipart-refused, or unhandled),
the reason order (answer marker, then the body's ``code``, then ``unknown``),
Firestore reads summed by answer, other methods and routes untouched, the kill
switch, and that the answer clients act on is unchanged.
"""

import asyncio
import json

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason
from utils.multipart import MultipartMaxPartSizeRoute, max_part_size
from utils.observability.firestore_request_reads import trace_request_reads
from utils.sync import admission_responses
from utils.sync import capture_receipt_telemetry as telemetry
from utils.sync import record_token_lease
from utils.sync import upload_response_attribution as attribution
from utils.sync.admission_responses import privacy_blocked_response

SYNC = '/v2/sync-local-files'


def _count(route=SYNC, **labels) -> float:
    total = 0.0
    for metric in REGISTRY.collect():
        if metric.name != 'omi_sync_upload_responses':
            continue
        for sample in metric.samples:
            if sample.name.endswith('_total') and sample.labels.get('route') == route:
                if all(sample.labels.get(key) == value for key, value in labels.items()):
                    total += sample.value
    return total


def _reads(route=SYNC, **labels) -> float:
    value = REGISTRY.get_sample_value('omi_sync_upload_firestore_reads_total', {'route': route, **labels})
    return value or 0.0


def _client(endpoint, *, path=SYNC, methods=('POST',), dependencies=()) -> TestClient:
    app = FastAPI()
    router = APIRouter(route_class=MultipartMaxPartSizeRoute)
    router.add_api_route(path, endpoint, methods=list(methods), dependencies=list(dependencies))
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _switch_on(monkeypatch):
    monkeypatch.delenv(attribution.SWITCH, raising=False)


def test_marked_wait_counts_its_reason_and_the_reads_it_cost():
    async def endpoint():
        trace_request_reads(3)
        await asyncio.to_thread(trace_request_reads, 2)  # executor reads ride the copied context
        response = JSONResponse(status_code=503, content={'code': 'record_capture_pending'})
        telemetry.mark(response, reason='audio_coverage_unproven', branch='coverage', memo='hit')
        return response

    labels = {'status': '503', 'reason': 'audio_coverage_unproven', 'branch': 'coverage', 'memo': 'hit'}
    before, reads_before = _count(**labels), _reads(status='503', reason='audio_coverage_unproven')
    response = _client(endpoint).post(SYNC)
    assert response.status_code == 503 and response.json() == {'code': 'record_capture_pending'}
    assert _count(**labels) == before + 1
    assert _reads(status='503', reason='audio_coverage_unproven') == reads_before + 5


def test_unmarked_json_refusal_falls_back_to_its_body_code():
    async def endpoint():
        return JSONResponse(
            status_code=503, headers={'Retry-After': '60'}, content={'code': 'sync_ledger_fence_cutover'}
        )

    labels = {'status': '503', 'reason': 'sync_ledger_fence_cutover', 'branch': 'body_code'}
    before = _count(**labels)
    response = _client(endpoint).post(SYNC)
    assert response.status_code == 503 and response.headers['Retry-After'] == '60'
    assert _count(**labels) == before + 1


def test_unmarked_http_exception_is_unknown_not_dropped():
    async def endpoint():
        raise HTTPException(503, 'Retain local audio')

    labels = {'status': '503', 'reason': 'unknown', 'branch': 'http_exception'}
    before = _count(**labels)
    assert _client(endpoint).post(SYNC).status_code == 503
    assert _count(**labels) == before + 1


def test_unlisted_token_codes_never_reach_a_label():
    async def endpoint():
        return JSONResponse(status_code=409, content={'code': 'u123abc'})

    before = _count(status='409', reason='unknown', branch='body_code_unlisted')
    _client(endpoint).post(SYNC)
    assert _count(status='409', reason='unknown', branch='body_code_unlisted') == before + 1


def test_not_durable_cause_survives_the_finalizer_rewrap(monkeypatch):
    """Reviewer finding: a 2xx without a durable append is caught by the finalizer's own except."""
    monkeypatch.setattr(record_token_lease.lease, 'token_lease_mode', lambda: 'on')

    async def finish(*args, **kwargs):
        return None

    monkeypatch.setattr(record_token_lease, 'run_blocking', finish)

    @record_token_lease.custody_upload
    async def endpoint():
        record_token_lease._upload.get().update(uid='u', cid='c', session='custody:j')
        return JSONResponse(status_code=202, content={'job_id': 'j'})

    labels = {'status': '503', 'reason': 'custody_not_durable', 'branch': 'custody_lease'}
    before = _count(**labels)
    response = _client(endpoint).post(SYNC)
    assert response.status_code == 503
    assert response.json() == {'detail': 'Retain local audio and retry custody admission'}  # unchanged answer
    assert _count(**labels) == before + 1


def test_free_text_codes_never_reach_a_label():
    async def endpoint():
        return JSONResponse(status_code=409, content={'code': 'Owner 1234 said: no!'})

    before = _count(status='409', reason='unknown', branch='unmarked')
    _client(endpoint).post(SYNC)
    assert _count(status='409', reason='unknown', branch='unmarked') == before + 1


def test_custody_wrapper_503s_carry_their_branch():
    async def endpoint():
        raise record_token_lease._custody_503(
            'Retain local audio and retry custody admission', 'custody_begin_unavailable'
        )

    labels = {'status': '503', 'reason': 'custody_begin_unavailable', 'branch': 'custody_lease'}
    before = _count(**labels)
    response = _client(endpoint).post(SYNC)
    assert response.status_code == 503
    assert response.json() == {'detail': 'Retain local audio and retry custody admission'}
    assert _count(**labels) == before + 1


def test_dependency_exit_is_counted_once():
    def limiter():
        error = HTTPException(503, 'Coverage rate limiter unavailable')
        telemetry.mark(error, reason='coverage_limiter_unavailable', branch='limiter', memo='-')
        raise error

    async def endpoint():
        return Response(status_code=202)

    labels = {'status': '503', 'reason': 'coverage_limiter_unavailable', 'branch': 'limiter'}
    before, total = _count(**labels), _count()
    _client(endpoint, dependencies=[Depends(limiter)]).post(SYNC)
    assert _count(**labels) == before + 1 and _count() == total + 1


def test_accepted_and_unhandled_answers_are_counted():
    async def accept():
        return JSONResponse(status_code=202, content={'job_id': 'j'})

    async def crash():
        raise RuntimeError('boom')

    accepted, crashed = _count(status='202', reason='accepted'), _count(status='exception', reason='unknown')
    assert _client(accept).post(SYNC).status_code == 202
    assert _client(crash).post(SYNC).status_code == 500
    assert _count(status='202', reason='accepted') == accepted + 1
    assert _count(status='exception', reason='unknown') == crashed + 1


def test_multipart_refusal_before_the_handler_is_counted():
    @max_part_size(16)
    async def endpoint():
        return Response(status_code=202)

    labels = {'status': '400', 'reason': 'too_large', 'branch': 'body_code'}
    before, total = _count(**labels), _count()
    response = _client(endpoint).post(SYNC, files={'files': ('a.bin', b'x' * 64)})
    assert response.status_code == 400 and response.json()['code'] == 'too_large'
    assert _count(**labels) == before + 1
    assert _count() == total + 1


def test_receipt_route_is_counted_and_keeps_its_503_record(capsys):
    async def endpoint():
        response = JSONResponse(status_code=503, content={'code': 'record_capture_pending'})
        telemetry.mark(response, reason='record_jobs_missing', branch='conversation', memo='miss')
        return response

    before = _count(route=telemetry.ROUTE, reason='record_jobs_missing')
    _client(endpoint, path=telemetry.ROUTE).post(telemetry.ROUTE)
    assert _count(route=telemetry.ROUTE, reason='record_jobs_missing') == before + 1
    assert telemetry.EVENT in capsys.readouterr().out


def test_other_methods_and_routes_and_the_kill_switch_are_untouched(monkeypatch):
    async def endpoint():
        trace_request_reads(7)
        return Response(status_code=204)

    total = _count()
    _client(endpoint, methods=('PUT',)).put(SYNC)
    _client(endpoint, path='/v2/other').post('/v2/other')
    assert _count() == total
    monkeypatch.setenv(attribution.SWITCH, 'off')
    _client(endpoint).post(SYNC)
    assert _count() == total


def test_attribution_never_raises():
    class Hostile:
        status_code = 503

        @property
        def body(self):
            raise RuntimeError('unreadable')

    assert attribution.attribute(Hostile()) == ('other', 'unknown', 'attribution_error', '-')
    assert attribution.attribute(object()) == ('exception', 'unknown', 'unmarked', '-')


def test_reason_vocabulary_covers_every_live_wait_reason():
    from utils.batch_pipeline.live_upload import RecordUploadWait

    assert {reason.value for reason in RecordUploadWait} <= attribution.REASONS
    assert attribution.bounded_reason('not_a_reason') == 'unknown'


@pytest.mark.parametrize(
    'code', ['audio_decode_failed', 'fair_use_restricted', 'invalid_capture_time', 'sync_batch_privacy_blocked']
)
def test_typed_refusals_from_the_upload_paths_keep_their_code(code):
    """Delta review: these refusals were counted as body_code_unlisted."""
    answer = JSONResponse(status_code=403, content={'code': code})
    assert attribution.attribute(answer) == ('403', code, 'body_code', '-')


PRIVACY = 'sync_batch_privacy_blocked'


@pytest.mark.parametrize(
    'reason', sorted({reason.value for reason in BatchPrivacyReason} | admission_responses._UNLISTED_PRIVACY_TEXTS)
)
def test_privacy_refusal_names_its_reason_on_the_branch_and_keeps_the_answer(reason):
    """#28256: the 409 is the same for every reason; only the counter's branch tells them apart."""
    unnamed, named = privacy_blocked_response(), privacy_blocked_response(BatchPrivacyBlocked(reason))
    assert telemetry.bounded(reason) == reason
    assert (named.status_code, named.body, named.raw_headers) == (
        unnamed.status_code,
        unnamed.body,
        unnamed.raw_headers,
    )
    assert named.status_code == 409 and json.loads(named.body) == {
        'code': PRIVACY,
        'detail': 'Capture is unavailable for server processing',
    }
    assert attribution.attribute(named) == ('409', PRIVACY, reason, '-')
    # A call site with no caught error keeps today's labels.
    assert not hasattr(unnamed, telemetry.MARKER_ATTR)
    assert attribution.attribute(unnamed) == ('409', PRIVACY, 'body_code', '-')


@pytest.mark.parametrize('reason', ['conversation_deleted', 'recording_privacy_changed'])
def test_privacy_refusal_is_counted_once_under_its_reason(reason):
    async def endpoint():
        try:
            raise BatchPrivacyBlocked(reason)
        except BatchPrivacyBlocked as error:
            return privacy_blocked_response(error)

    labels = {'status': '409', 'reason': PRIVACY, 'memo': '-'}
    total, named = _count(**labels), _count(**labels, branch=reason)
    response = _client(endpoint).post(SYNC)
    assert response.status_code == 409
    assert response.json() == {'code': PRIVACY, 'detail': 'Capture is unavailable for server processing'}
    assert _count(**labels, branch=reason) == named + 1
    assert _count(**labels) == total + 1  # not also counted under body_code


@pytest.mark.parametrize('args', [(), ('Owner 123 deleted Conversation abc',), ('conversation_deleted ',), (object(),)])
def test_privacy_refusal_with_unsafe_exception_text_folds_to_unknown(args):
    answer = privacy_blocked_response(BatchPrivacyBlocked(*args))
    assert attribution.attribute(answer) == ('409', PRIVACY, 'unknown', '-')


@pytest.mark.parametrize('route', [SYNC, telemetry.ROUTE])
@pytest.mark.parametrize('raised', [False, True])
def test_unpaced_upload_refusal_gets_header_even_without_attribution(monkeypatch, route, raised):
    monkeypatch.setenv(attribution.SWITCH, 'false')

    async def endpoint():
        if raised:
            raise HTTPException(503, 'retry', headers={'X-Origin': 'lease'})
        return JSONResponse(status_code=503, content={}, headers={'X-Origin': 'lease'})

    response = _client(endpoint, path=route).post(route)
    assert response.status_code == 503
    assert response.headers['retry-after'] == '30'
    assert response.headers['x-origin'] == 'lease'
