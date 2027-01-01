"""Route-scoped attribution for final capture-receipt upload 503s (SCA-7276).

The receipt upload route's 503s must be countable by reason, branch and memo in
production without joining user data. These tests pin the one-event-per-final-
503 contract, the pre-handler limiter exit, the exact-original write branch, and
the closed vocabulary that keeps free text out of the record.
"""

import json
import logging

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.record_wal_capacity import CapacityExceeded
from utils.batch_pipeline import live_upload
from utils.capture import shared_receipt_http
from utils.multipart import MultipartMaxPartSizeRoute
from utils.sync import capture_receipt_telemetry as telemetry


def _events(stdout: str) -> list[dict]:
    events = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict) and payload.get('event') == telemetry.EVENT:
            events.append(payload)
    return events


def _client(endpoint, *, path=telemetry.ROUTE, dependencies=()) -> TestClient:
    app = FastAPI()
    router = APIRouter(route_class=MultipartMaxPartSizeRoute)
    router.add_api_route(path, endpoint, methods=['POST'], dependencies=list(dependencies))
    app.include_router(router)
    return TestClient(app)


def test_marked_final_503_emits_one_bounded_event(capsys):
    async def endpoint():
        response = JSONResponse(status_code=503, content={'code': 'record_capture_pending'})
        telemetry.mark(response, reason='record_jobs_missing', branch='conversation', memo='miss')
        return response

    response = _client(endpoint).post(telemetry.ROUTE)
    assert response.status_code == 503
    # Attribution must not change the body clients already act on.
    assert response.json() == {'code': 'record_capture_pending'}
    events = _events(capsys.readouterr().out)
    assert events == [
        {
            'event': telemetry.EVENT,
            'message': telemetry.EVENT,
            'route': telemetry.ROUTE,
            'status_code': 503,
            'reason': 'record_jobs_missing',
            'branch': 'conversation',
            'memo': 'miss',
            'severity': 'INFO',
        }
    ]


def test_pre_handler_limiter_503_is_counted_through_the_route(capsys):
    async def endpoint():
        return Response(status_code=202)

    def limiter():
        error = HTTPException(503, 'Coverage rate limiter unavailable')
        telemetry.mark(error, reason='coverage_limiter_unavailable', branch='limiter', memo='-')
        raise error

    response = _client(endpoint, dependencies=[Depends(limiter)]).post(telemetry.ROUTE)
    assert response.status_code == 503
    events = _events(capsys.readouterr().out)
    assert [(event['reason'], event['branch'], event['memo']) for event in events] == [
        ('coverage_limiter_unavailable', 'limiter', '-')
    ]


def test_raised_marked_503_emits_once_and_preserves_the_response(capsys):
    async def endpoint():
        error = HTTPException(503, 'Retain local audio and retry')
        telemetry.mark(error, reason='alias_write_failed', branch='-', memo='-')
        raise error

    response = _client(endpoint).post(telemetry.ROUTE)
    assert response.status_code == 503
    assert response.json() == {'detail': 'Retain local audio and retry'}
    events = _events(capsys.readouterr().out)
    assert len(events) == 1
    assert events[0]['reason'] == 'alias_write_failed'


def test_unmarked_503_reports_bounded_unknown(capsys):
    async def endpoint():
        return JSONResponse(status_code=503, content={'code': 'sync_batch_unavailable'})

    assert _client(endpoint).post(telemetry.ROUTE).status_code == 503
    events = _events(capsys.readouterr().out)
    assert [(event['reason'], event['branch'], event['memo']) for event in events] == [('unknown', '-', '-')]


def test_non_503_and_other_paths_emit_nothing(capsys):
    async def accepted():
        return Response(status_code=202)

    async def unavailable():
        return Response(status_code=503)

    assert _client(accepted).post(telemetry.ROUTE).status_code == 202
    assert _client(unavailable, path='/v2/sync-local-files').post('/v2/sync-local-files').status_code == 503
    assert _events(capsys.readouterr().out) == []


def test_vocabulary_folds_free_text_to_unknown(capsys):
    async def endpoint():
        response = JSONResponse(status_code=503, content={})
        telemetry.mark(response, reason='User 123 private title', branch='../etc', memo='sensitive@example.test')
        return response

    _client(endpoint).post(telemetry.ROUTE)
    events = _events(capsys.readouterr().out)
    assert [(event['reason'], event['branch'], event['memo']) for event in events] == [
        ('unknown', 'unknown', 'unknown')
    ]
    serialized = json.dumps(events)
    assert 'private' not in serialized and 'sensitive' not in serialized


def test_pending_response_carries_reason_branch_and_memo(capsys, caplog):
    with caplog.at_level(logging.INFO, logger=live_upload.__name__):
        response = live_upload._pending(
            live_upload.RecordUploadWait.AUDIO_COVERAGE_UNPROVEN, 'abcdef', path='coverage', memo='miss'
        )
    assert response.status_code == 503
    assert response.headers['retry-after'].endswith(' GMT')
    assert json.loads(bytes(response.body)) == {
        'code': 'record_capture_pending',
        'detail': 'Retain local audio until the registered record is complete',
        'retry_after_seconds': 30,
    }
    assert getattr(response, telemetry.MARKER_ATTR) == ('audio_coverage_unproven', 'coverage', 'miss')
    # The pre-existing custody line keeps its keys and bounded values.
    assert [record.getMessage() for record in caplog.records] == [
        'event=sync_record_upload outcome=pending reason=audio_coverage_unproven '
        'record=abcdef path=coverage memo=miss'
    ]
    assert _events(capsys.readouterr().out) == []


@pytest.mark.parametrize(
    'error,expected',
    [
        (RuntimeError('synthetic storage failure'), 'exact_original_write'),
        (CapacityExceeded('owner'), 'capacity'),
        (BatchPrivacyBlocked(), 'privacy'),
        (ValueError('unsupported WAL header'), 'wal_invalid'),
    ],
)
async def test_handoff_failure_is_named_apart_from_a_coverage_miss(monkeypatch, error, expected):
    async def unavailable(**_kwargs):
        raise error

    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff', unavailable)
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff_enabled', lambda: True)
    monkeypatch.setattr(live_upload, 'record_wal_settle_enabled', lambda: False)

    response = await live_upload._answer_registered_upload(
        object(),
        'synthetic-owner',
        'synthetic-conversation',
        'synthetic-content',
        ['synthetic-audio.bin'],
        'omi',
        'synthetic-device',
        {'record_lane_owner': live_upload.OWNER},
        'synthetic-content',
        {},
        [],
        None,
        envelope_allowed=True,
    )
    assert response.status_code == 503
    assert json.loads(bytes(response.body))['code'] == 'record_capture_pending'
    assert getattr(response, telemetry.MARKER_ATTR) == ('audio_coverage_unproven', expected, '-')


async def test_pre_handler_limiter_marks_the_raised_exception_before_the_route(monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise HTTPException(503, 'Coverage rate limiter unavailable')

    async def run_blocking(_executor, function, *args):
        return function(*args)

    monkeypatch.setattr(shared_receipt_http, 'run_blocking', run_blocking)
    monkeypatch.setattr(shared_receipt_http, 'limit_capture_query', unavailable)

    with pytest.raises(HTTPException) as raised:
        await shared_receipt_http.expand_upload(files=[], descriptor='{}', conversation_id='c', uid='u')

    assert raised.value.status_code == 503
    assert getattr(raised.value, telemetry.MARKER_ATTR) == ('coverage_limiter_unavailable', 'limiter', '-')
