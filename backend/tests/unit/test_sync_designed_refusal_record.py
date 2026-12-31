"""Designed sync-local-files 503s write exactly one guard-readable refusal record.

The Cloud Run rollout guard excludes a ``POST /v2/sync-local-files`` 503 from its
error rate only when a ``sync_upload_refused``
stdout line names that request's trace id (cloud-run-guard.json
``designed_refusals``). Failure 503s such as ``sync_dispatch_unavailable``, an
invalid fence setting failing closed, and a custody finalizer replacing the
handler's response write no record, so the guard counts them.
"""

import json

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse


from database import record_custody_append
from utils.sync import designed_refusal
from utils.sync import record_token_lease as custody_lease

TRACE = '0af7651916cd43dd8448eb211c80319c'


def _records(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if 'sync_upload_refused' in line]


def _event(reason, trace=TRACE):
    return {'event': 'sync_upload_refused', 'status': 503, 'class': 'designed', 'reason': reason, 'trace': trace}


def _refuse(reason='backfill_day_cap', header=f'{TRACE}/1;o=1'):
    @designed_refusal.designed_refusal_outcome
    async def handler():
        designed_refusal.mark_designed_refusal(reason, header)
        return JSONResponse(status_code=503, content={'code': 'backfill_capacity'})

    return handler


async def _run(stack):
    try:
        return await stack()
    except HTTPException as error:
        return error


@pytest.mark.parametrize(
    'header, trace',
    [
        (f'{TRACE}/1;o=1', TRACE),
        (TRACE.upper() + '/77', TRACE),
        (TRACE, TRACE),
        (None, '-'),
        ('not-a-trace/1', '-'),
        (TRACE + 'ff/1', '-'),
    ],
)
@pytest.mark.asyncio
async def test_record_names_the_cloud_trace_id(capsys, header, trace):
    response = await designed_refusal.records_designed_refusals(_refuse(header=header))()
    assert response.status_code == 503
    assert _records(capsys) == [_event('backfill_day_cap', trace)]


@pytest.mark.asyncio
async def test_record_does_not_leak_free_text(capsys):
    await designed_refusal.records_designed_refusals(_refuse('private/file.wav'))()
    assert _records(capsys) == [_event('other')]


@pytest.mark.asyncio
async def test_a_raised_designed_503_is_recorded_once_and_still_raised(capsys):
    @designed_refusal.designed_refusal_outcome
    async def handler():
        designed_refusal.mark_designed_refusal('retained_recovery_disabled', TRACE)
        raise HTTPException(503, detail='Historical recovery is paused; retain local audio')

    raised = await _run(designed_refusal.records_designed_refusals(handler))
    assert isinstance(raised, HTTPException) and raised.status_code == 503
    assert len(_records(capsys)) == 1


@pytest.mark.asyncio
async def test_mark_without_the_outer_recorder_writes_nothing(capsys):
    await _refuse()()
    assert _records(capsys) == []


@pytest.mark.asyncio
async def test_a_wrapper_that_replaces_the_designed_503_leaves_it_unrecorded(capsys):
    inner = _refuse()

    async def replacing():
        await inner()
        return JSONResponse(status_code=503, content={'code': 'other'})

    response = await designed_refusal.records_designed_refusals(replacing)()
    assert response.status_code == 503
    assert _records(capsys) == []


def _custody_stack(monkeypatch, finish):
    monkeypatch.setattr(custody_lease.lease, 'token_lease_mode', lambda: 'on')
    monkeypatch.setattr(record_custody_append, 'finish', finish)

    @designed_refusal.designed_refusal_outcome
    async def handler():
        # The handler acquired a custody session, then refused by design.
        custody_lease._upload.get().update(uid='uid-1', cid='conv-1', session='custody:job-1')
        designed_refusal.mark_designed_refusal('retained_recovery_disabled', TRACE)
        return JSONResponse(status_code=503, content={'code': 'sync_batch_unavailable'})

    return designed_refusal.records_designed_refusals(custody_lease.custody_upload(handler))


@pytest.mark.asyncio
async def test_custody_finalizer_failure_after_a_designed_refusal_is_not_recorded(monkeypatch, capsys):
    def finish(*_a, **_k):
        raise RuntimeError('custody store unavailable')

    outcome = await _run(_custody_stack(monkeypatch, finish))
    # The finalizer's own 503 replaced the designed response: it must count.
    assert isinstance(outcome, HTTPException) and outcome.status_code == 503
    assert outcome.detail == 'Retain local audio and retry custody admission'
    assert _records(capsys) == []


@pytest.mark.asyncio
async def test_designed_refusal_is_recorded_when_custody_finalizes_cleanly(monkeypatch, capsys):
    finished = []
    outcome = await _run(_custody_stack(monkeypatch, lambda *a, **k: finished.append(k)))
    assert outcome.status_code == 503 and finished == [{'accepted': False, 'late_observed': False}]
    assert len(_records(capsys)) == 1
