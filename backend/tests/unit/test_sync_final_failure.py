import asyncio
import logging

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.responses import StreamingResponse

from utils.observability.sync_failure import (
    SyncFinalFailureMiddleware,
    mark_sync_deadline,
    mark_sync_failure,
    set_sync_failure_phase,
)
from utils.other.timeout import TimeoutMiddleware
from utils.sync import designed_refusal

TRACE_ID = '0af7651916cd43dd8448eb211c80319c'
UPLOAD = '/v2/sync-local-files'
RECONCILE = '/v1/conversations-v3/reconcile'


@pytest.fixture
def app():
    app = FastAPI()
    app.add_middleware(TimeoutMiddleware, paths_timeout={RECONCILE: 0.05})
    app.add_middleware(SyncFinalFailureMiddleware)
    return app


def _send(app, path, cloud_header=f'{TRACE_ID}/1;o=1'):
    return TestClient(app, raise_server_exceptions=False).post(
        path,
        headers={'X-Cloud-Trace-Context': cloud_header, 'traceparent': f"00-{'a' * 32}-{'b' * 16}-01"},
        json={'uid': 'private-account-id'},
    )


def _markers(caplog):
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == 'utils.observability.sync_failure' and r.getMessage().startswith('event=sync_final_5xx ')
    ]


def test_intake_failure_uses_registered_route_and_bounded_trace_link(app, caplog):
    @app.post(UPLOAD)
    async def intake():
        set_sync_failure_phase('admit')
        mark_sync_failure(503, 'firestore_contention')
        return JSONResponse(status_code=503, content={'uid': 'private-account-id'})

    assert _send(app, f'{UPLOAD}?uid=private-account-id').status_code == 503
    assert _markers(caplog) == [
        f'event=sync_final_5xx method=POST route={UPLOAD} phase=admit reason=firestore_contention status=503 trace={TRACE_ID}'
    ]


def test_reconcile_deadline_uses_current_phase_and_final_reason(app, caplog):
    @app.post(RECONCILE)
    async def reconcile():
        set_sync_failure_phase('summary')
        mark_sync_failure(503, 'owner_busy')
        await asyncio.sleep(0.2)

    assert _send(app, RECONCILE).status_code == 504
    assert _markers(caplog) == [
        f'event=sync_final_5xx method=POST route={RECONCILE} phase=summary reason=deadline status=504 trace={TRACE_ID}'
    ]


@pytest.mark.parametrize('replacement', [False, True])
def test_only_the_existing_exact_designed_refusal_suppresses_diagnostics(app, caplog, replacement):
    @designed_refusal.designed_refusal_outcome
    async def refuse():
        designed_refusal.mark_designed_refusal('private-account-id', 'dispatch_hold', TRACE_ID)
        return JSONResponse(status_code=503, content={})

    @app.post(UPLOAD)
    @designed_refusal.records_designed_refusals
    async def intake():
        result = await refuse()
        if replacement:
            raise HTTPException(503, 'replacement')
        return result

    with caplog.at_level(logging.INFO):
        assert _send(app, UPLOAD).status_code == 503
    guard_records = [r for r in caplog.records if r.getMessage().startswith('sync_upload_refused ')]
    assert len(guard_records) == (0 if replacement else 1)
    assert len(_markers(caplog)) == (1 if replacement else 0)


def test_unhandled_500_uses_template_and_does_not_log_exception_or_raw_url(app, caplog):
    @app.post('/internal/{account}')
    async def broken(account: str):
        set_sync_failure_phase(account)
        raise RuntimeError(account)

    assert _send(app, '/internal/private-account-id', cloud_header='private-account-id').status_code == 500
    assert _markers(caplog) == [
        'event=sync_final_5xx method=POST route=/internal/{account} phase=request '
        f"reason=unhandled_exception status=500 trace={'a' * 32}"
    ]


def test_late_exception_cannot_reclassify_started_response(app, caplog):
    @app.post(UPLOAD)
    async def intake():
        async def stream():
            yield b'accepted'
            raise RuntimeError('late failure')

        return StreamingResponse(stream())

    assert _send(app, UPLOAD).status_code == 200
    assert _markers(caplog) == []


def test_deadline_keeps_the_phase_when_late_handler_work_advances(app, caplog):
    @app.post(RECONCILE)
    async def reconcile():
        set_sync_failure_phase('summary')
        mark_sync_deadline()
        set_sync_failure_phase('reconcile')
        mark_sync_failure(503, 'owner_busy')
        return JSONResponse(status_code=504, content={})

    assert _send(app, RECONCILE).status_code == 504
    assert _markers(caplog) == [
        f'event=sync_final_5xx method=POST route={RECONCILE} phase=summary reason=deadline status=504 trace={TRACE_ID}'
    ]
